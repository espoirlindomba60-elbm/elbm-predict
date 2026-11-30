"""Connecteur PitchAPI pour les fixtures et la forme récente des équipes."""
import asyncio
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from difflib import SequenceMatcher
import re
import unicodedata

from .database import connect

BASE = "https://api.pitchapi.dev/v1"
TZ = os.getenv("APP_TIMEZONE", "Africa/Kinshasa")
MIN_GAP = float(os.getenv("PITCHAPI_MIN_GAP", "0.12"))
_gate = asyncio.Lock()
_last = [0.0]
_team_leagues = {}


class ApiError(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.message = message
        self.status = status


def _http(path, params, key):
    query = f"?{urllib.parse.urlencode(params)}" if params else ""
    req = urllib.request.Request(
        f"{BASE}{path}{query}",
        headers={"X-API-KEY": key, "Accept": "application/json", "User-Agent": "ELBM-Predict/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode("utf-8"))
            err = payload.get("error", {})
            code = err.get("code", "")
            message = err.get("message", "")
        except Exception:
            code, message = "", ""
        if exc.code == 401:
            raise ApiError("Clé PitchAPI invalide ou absente. Configure PITCHAPI_API_KEY dans Railway.", 503)
        if exc.code == 403:
            raise ApiError(f"Accès PitchAPI refusé ({code or 'PLAN_UPGRADE_REQUIRED'}): {message or 'vérifie le forfait et la saison.'}", 403)
        if exc.code == 429:
            raise ApiError(f"Quota PitchAPI atteint ({code or 'RATE_LIMIT_EXCEEDED'}). Réessaie après le délai indiqué par le fournisseur.", 429)
        raise ApiError(f"PitchAPI a répondu avec l'erreur HTTP {exc.code}: {message or 'erreur distante'}")
    except Exception as exc:
        raise ApiError(f"Impossible de joindre PitchAPI : {str(exc)[:160]}")

    if not isinstance(payload, dict):
        raise ApiError("Réponse PitchAPI invalide.")
    if payload.get("error"):
        err = payload["error"]
        raise ApiError(f"PitchAPI ({err.get('code', 'ERROR')}): {err.get('message', 'erreur inconnue')}")
    if "data" not in payload:
        raise ApiError("La réponse PitchAPI ne contient pas le champ data.")
    return payload["data"]


async def _api(path, **params):
    key = os.getenv("PITCHAPI_API_KEY", "").strip()
    if not key:
        raise ApiError("La clé PitchAPI n'est pas configurée sur Railway (variable PITCHAPI_API_KEY).", 503)
    async with _gate:
        delay = MIN_GAP - (time.monotonic() - _last[0])
        if delay > 0:
            await asyncio.sleep(delay)
        try:
            data = await asyncio.to_thread(_http, path, params, key)
        finally:
            _last[0] = time.monotonic()
    return data


# Cache SQLite partagé avec le reste de l'application.
def _cache_get(key, max_age):
    with connect() as con:
        con.execute("CREATE TABLE IF NOT EXISTS api_cache (key TEXT PRIMARY KEY, fetched_at REAL NOT NULL, payload TEXT NOT NULL)")
        row = con.execute("SELECT fetched_at, payload FROM api_cache WHERE key = ?", (key,)).fetchone()
    return json.loads(row[1]) if row and time.time() - row[0] <= max_age else None


def _cache_set(key, obj):
    with connect() as con:
        con.execute("CREATE TABLE IF NOT EXISTS api_cache (key TEXT PRIMARY KEY, fetched_at REAL NOT NULL, payload TEXT NOT NULL)")
        con.execute("INSERT OR REPLACE INTO api_cache VALUES (?, ?, ?)", (key, time.time(), json.dumps(obj)))


def _plain(value):
    value = unicodedata.normalize("NFKD", (value or "").lower())
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]", " ", value)


STOP = {"fc", "cf", "sc", "ac", "as", "afc", "city", "club", "de", "du", "la", "le", "the", "sv", "fk", "sk", "bk"}


def _tokens(name):
    tokens = [t for t in _plain(name).split() if t not in STOP]
    return tokens or _plain(name).split()


def _similarity(a, b):
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    full = SequenceMatcher(None, " ".join(ta), " ".join(tb)).ratio()
    return full


def _normalize_fixture(match):
    home = match.get("home_team") or {}
    away = match.get("away_team") or {}
    league = match.get("league") or {}
    if not home.get("id") or not away.get("id"):
        return None
    return {
        "id": match.get("id"),
        "hid": home.get("id"), "home": home.get("name", ""),
        "aid": away.get("id"), "away": away.get("name", ""),
        "league_id": league.get("id"), "league": league.get("name", ""),
        "country": league.get("country_code", ""),
    }


async def day_fixtures(date):
    cache_key = f"pitch:day:v1:{date}"
    cached = _cache_get(cache_key, 3 * 3600)
    if cached is not None:
        fixtures = cached
        from_cache = True
    else:
        data = await _api(f"/date/{date}", status="all")
        fixtures = [item for raw in data.get("matches", []) if (item := _normalize_fixture(raw))]
        _cache_set(cache_key, fixtures)
        from_cache = False
    for fixture in fixtures:
        league_id = fixture.get("league_id")
        if league_id:
            _team_leagues[str(fixture["hid"])] = league_id
            _team_leagues[str(fixture["aid"])] = league_id
    return fixtures, from_cache


def match_fixture(fixtures, home, away, competition=""):
    """Associe un match bookmaker à une fixture PitchAPI."""
    best, best_score, swapped = None, 0.0, False
    for fixture in fixtures:
        direct = (_similarity(home, fixture["home"]) + _similarity(away, fixture["away"])) / 2
        reverse = (_similarity(home, fixture["away"]) + _similarity(away, fixture["home"])) / 2 - 0.05
        score, is_swapped = (direct, False) if direct >= reverse else (reverse, True)
        if competition and fixture.get("league"):
            comp_score = _similarity(competition, fixture["league"])
            if comp_score >= 0.72:
                score += 0.04
        if score > best_score:
            best, best_score, swapped = fixture, score, is_swapped
    return (best, best_score, swapped) if best and best_score >= 0.62 else (None, best_score, False)


def _parse_timestamp(value):
    if not value:
        return 0.0
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def _form_stats(team_id, matches):
    rows = []
    for match in matches:
        home = match.get("home_team") or {}
        away = match.get("away_team") or {}
        gh, ga = match.get("score_home"), match.get("score_away")
        if gh is None or ga is None:
            continue
        is_home = str(home.get("id")) == str(team_id)
        gf, gc = (gh, ga) if is_home else (ga, gh)
        rows.append({"ts": _parse_timestamp(match.get("time_utc") or match.get("date")),
                     "gf": int(gf), "gc": int(gc), "tot": int(gh) + int(ga)})
    rows.sort(key=lambda item: item["ts"], reverse=True)
    rows = rows[:10]
    n = len(rows)
    if not n:
        return {"n": 0}
    avg = lambda values: round(sum(values) / len(values), 3)
    wins = sum(r["gf"] > r["gc"] for r in rows)
    draws = sum(r["gf"] == r["gc"] for r in rows)
    return {
        "n": n, "wins": wins, "draws": draws, "losses": n - wins - draws,
        "results": "".join("V" if r["gf"] > r["gc"] else "N" if r["gf"] == r["gc"] else "D" for r in rows),
        "ppg": round((3 * wins + draws) / n, 3),
        "scored": avg([r["gf"] for r in rows]),
        "conceded": avg([r["gc"] for r in rows]),
        "total": avg([r["tot"] for r in rows]),
        "btts": avg([r["gf"] > 0 and r["gc"] > 0 for r in rows]),
        "over15": avg([r["tot"] > 1.5 for r in rows]),
        "over25": avg([r["tot"] > 2.5 for r in rows]),
        "over35": avg([r["tot"] > 3.5 for r in rows]),
        "clean": avg([r["gc"] == 0 for r in rows]),
        "failed": avg([r["gf"] == 0 for r in rows]),
        # Le listing des résultats ne fournit pas le score à la mi-temps.
        "hn": 0, "h1": 0, "h2": 0, "h1more": 0, "eq": 0, "h2more": 0,
        "halftime_available": False,
    }


async def _played_matches_on_date(date):
    """Retourne les matchs terminés d'une date, toutes compétitions confondues.

    Le cache est partagé entre les équipes : une date déjà téléchargée n'est
    pas redemandée pour chaque club.
    """
    cache_key = f"pitch:played-day:v1:{date}"
    # La date du jour peut recevoir de nouveaux scores au fil des heures.
    # Les dates passées sont stables et peuvent être conservées plus longtemps.
    max_age = 120 if date == datetime.now(timezone.utc).date().isoformat() else 24 * 3600
    cached = _cache_get(cache_key, max_age)
    if cached is not None:
        return cached, True

    data = await _api(f"/date/{date}", status="played")
    matches = data.get("matches", []) if isinstance(data, dict) else []
    # On garde les objets bruts : _form_stats utilise les scores, les équipes
    # et l'horodatage fournis par PitchAPI.
    _cache_set(cache_key, matches)
    return matches, False


async def team_form(team_id, league_id=None):
    """Forme des 10 derniers matchs terminés, toutes compétitions confondues.

    L'ancienne version interrogeait /leagues/{id}/matches : elle excluait donc
    les coupes et compétitions européennes. On parcourt maintenant les dates
    UTC, dont l'endpoint renvoie les matchs de toutes les compétitions.
    """
    team_id = str(team_id)
    cache_key = f"pitch:form:allcomps:v2:{team_id}"
    cached = _cache_get(cache_key, 30 * 60)
    if cached is not None:
        return cached, True

    found = []
    cache_hits = 0
    today = datetime.now(timezone.utc).date()

    # 120 jours suffisent normalement à retrouver 10 rencontres. Les jours
    # téléchargés sont mis en cache afin de limiter les appels API.
    for offset in range(120):
        date = (today - timedelta(days=offset)).isoformat()
        day_matches, was_cached = await _played_matches_on_date(date)
        cache_hits += int(was_cached)
        for match in day_matches:
            home_id = str((match.get("home_team") or {}).get("id", ""))
            away_id = str((match.get("away_team") or {}).get("id", ""))
            if team_id in (home_id, away_id):
                found.append(match)
        # Les dates sont parcourues de la plus récente à la plus ancienne.
        # Dès que 10 matchs ont été trouvés, on peut arrêter.
        if len(found) >= 10:
            break

    form = _form_stats(team_id, found)
    form.update({
        "source": "PitchAPI",
        "historical": False,
        "season": None,
        "league_id": league_id or _team_leagues.get(team_id),
        "league": "Toutes compétitions",
        "competitions_included": True,
        "warning": (
            "Forme calculée sur les derniers matchs terminés, toutes compétitions confondues. Les scores de mi-temps ne sont pas fournis par cette liste."
            if form.get("n") else "Aucun résultat récent trouvé pour cette équipe sur les 120 derniers jours."
        ),
    })
    _cache_set(cache_key, form)
    return form, cache_hits > 0 and len(found) >= 10
