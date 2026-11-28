"""Forme récente via API-Football (API-Sports v3).
Configure la variable d'environnement API_FOOTBALL_KEY pour activer cette source.
Sans clé ou si l'API est indisponible, le reste de l'analyse continue sans forme récente.
"""
import asyncio
import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path

# Charge automatiquement les variables du fichier .env situé à côté de ce module.
# Les variables déjà définies dans le système restent prioritaires.
def _load_local_env():
    env_file = Path(__file__).resolve().with_name(".env")
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        value = value.strip().strip('"').strip("'")
        if name and name not in os.environ:
            os.environ[name] = value


_load_local_env()

BASE_URL = "https://v3.football.api-sports.io"
_CACHE = {}
_CACHE_TTL = 12 * 60 * 60
_SEMAPHORE = asyncio.Semaphore(4)


def _request(path, params):
    key = os.getenv("API_FOOTBALL_KEY", "").strip()
    if not key:
        return None
    query = urllib.parse.urlencode(params)
    req = urllib.request.Request(
        f"{BASE_URL}/{path}?{query}",
        headers={"x-apisports-key": key, "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=18) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if payload.get("errors"):
        return None
    return payload.get("response") or []


def _rate(n, total):
    return round((n / total) * 100, 1) if total else None


def _team_form(team_name):
    now = time.time()
    cached = _CACHE.get(team_name.lower())
    if cached and now - cached[0] < _CACHE_TTL:
        return cached[1]
    found = _request("teams", {"search": team_name})
    if not found:
        return None
    # Priorité au nom le plus proche, sans inventer d'identité si aucun résultat.
    target = team_name.casefold().strip()
    team = next((x.get("team", {}) for x in found
                 if (x.get("team", {}).get("name", "").casefold().strip() == target)), None)
    if team is None:
        team = found[0].get("team", {})
    team_id = team.get("id")
    if not team_id:
        return None
    fixtures = _request("fixtures", {"team": team_id, "last": 10}) or []
    if not fixtures:
        return None

    wins = draws = losses = over25 = btts = 0
    ht_wins = ht_draws = ht_losses = ht_over05 = 0
    gf = ga = ht_gf = ht_ga = 0
    valid = 0
    for item in fixtures:
        teams = item.get("teams", {})
        goals = item.get("goals", {})
        score = item.get("score", {})
        full = score.get("fulltime", {})
        half = score.get("halftime", {})
        home_id = teams.get("home", {}).get("id")
        is_home = home_id == team_id
        own, opp = (goals.get("home"), goals.get("away")) if is_home else (goals.get("away"), goals.get("home"))
        h_own, h_opp = (half.get("home"), half.get("away")) if is_home else (half.get("away"), half.get("home"))
        if own is None or opp is None:
            continue
        valid += 1
        gf += own; ga += opp
        wins += own > opp; draws += own == opp; losses += own < opp
        over25 += own + opp > 2
        btts += own > 0 and opp > 0
        if h_own is not None and h_opp is not None:
            ht_gf += h_own; ht_ga += h_opp
            ht_wins += h_own > h_opp; ht_draws += h_own == h_opp; ht_losses += h_own < h_opp
            ht_over05 += h_own + h_opp > 0
    if not valid:
        return None
    result = {
        "team": team.get("name", team_name), "matches": valid,
        "wins": wins, "draws": draws, "losses": losses,
        "win_rate": _rate(wins, valid), "draw_rate": _rate(draws, valid), "loss_rate": _rate(losses, valid),
        "goals_for_avg": round(gf / valid, 2), "goals_against_avg": round(ga / valid, 2),
        "over25_rate": _rate(over25, valid), "btts_rate": _rate(btts, valid),
        "ht_wins": ht_wins, "ht_draws": ht_draws, "ht_losses": ht_losses,
        "ht_win_rate": _rate(ht_wins, valid), "ht_draw_rate": _rate(ht_draws, valid),
        "ht_loss_rate": _rate(ht_losses, valid), "ht_over05_rate": _rate(ht_over05, valid),
    }
    _CACHE[team_name.lower()] = (now, result)
    return result


async def enrich_matches_with_recent_form(matches):
    """Ajoute les dix derniers matchs de chaque équipe si API_FOOTBALL_KEY est configurée."""
    if not os.getenv("API_FOOTBALL_KEY", "").strip():
        for match in matches:
            match["recent_form"] = None
            match["form_status"] = "Clé API_FOOTBALL_KEY non configurée"
        return matches

    async def fetch(name):
        async with _SEMAPHORE:
            try:
                return await asyncio.to_thread(_team_form, name)
            except Exception:
                return None

    names = {name for match in matches for name in (match.get("home", ""), match.get("away", "")) if name}
    forms = dict(zip(names, await asyncio.gather(*(fetch(name) for name in names))))
    for match in matches:
        home = forms.get(match.get("home", ""))
        away = forms.get(match.get("away", ""))
        match["recent_form"] = {"home": home, "away": away} if home and away else None
        match["form_status"] = "10 derniers matchs chargés" if home and away else "Historique indisponible pour une équipe"
    return matches
