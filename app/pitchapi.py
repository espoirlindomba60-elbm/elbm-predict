"""Connecteur PitchAPI pour les fixtures et la forme récente des équipes."""
import asyncio
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta, time as dt_time
from zoneinfo import ZoneInfo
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
        "kickoff_utc": match.get("time_utc") or match.get("date"),
        "status": match.get("status") or "unknown",
    }


async def day_fixtures(date, force=False):
    """Retourne les rencontres PitchAPI d'une date UTC (fixtures et résultats)."""
    cache_key = f"pitch:day:v2:{date}"
    cached = None if force else _cache_get(cache_key, 20 * 60)
    if cached is not None:
        fixtures, from_cache = cached, True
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


async def local_day_fixtures(force=False, now=None):
    """Renvoie les matchs du jour civil dans APP_TIMEZONE, même autour de minuit UTC.

    L'endpoint PitchAPI attend une date UTC : on interroge donc toutes les dates UTC
    recouvrant la journée locale, puis on filtre sur le vrai coup d'envoi local.
    """
    tz = ZoneInfo(TZ)
    now = now or datetime.now(tz)
    if now.tzinfo is None:
        now = now.replace(tzinfo=tz)
    local_date = now.astimezone(tz).date()
    start_local = datetime.combine(local_date, dt_time.min, tzinfo=tz)
    end_local = start_local + timedelta(days=1)
    first_utc = start_local.astimezone(timezone.utc).date()
    last_utc = (end_local - timedelta(microseconds=1)).astimezone(timezone.utc).date()
    dates = []
    cursor = first_utc
    while cursor <= last_utc:
        dates.append(cursor.isoformat())
        cursor += timedelta(days=1)
    collected, cache_flags = [], []
    for utc_date in dates:
        rows, cached = await day_fixtures(utc_date, force=force)
        collected.extend(rows)
        cache_flags.append(cached)
    unique = {str(row.get("id")): row for row in collected if row.get("id")}
    result = []
    for row in unique.values():
        kickoff = row.get("kickoff_utc")
        if not kickoff:
            continue
        try:
            instant = datetime.fromisoformat(kickoff.replace("Z", "+00:00"))
            if instant.tzinfo is None:
                instant = instant.replace(tzinfo=timezone.utc)
            local_kickoff = instant.astimezone(tz)
        except Exception:
            continue
        if local_kickoff.date() != local_date:
            continue
        row["kickoff"] = local_kickoff.strftime("%H:%M")
        row["kickoff_local"] = local_kickoff.isoformat()
        result.append(row)
    result.sort(key=lambda item: item.get("kickoff_local", ""))
    return result, all(cache_flags), local_date.isoformat()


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
                     "id": match.get("id"), "gf": int(gf), "gc": int(gc),
                     "tot": int(gh) + int(ga), "was_home": is_home})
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
        "recent_match_ids": [r["id"] for r in rows if r.get("id")],
        "home_matches": sum(1 for r in rows if r.get("was_home")),
        "away_matches": sum(1 for r in rows if not r.get("was_home")),
        # Le listing des résultats ne fournit pas le score à la mi-temps.
        "hn": 0, "h1": 0, "h2": 0, "h1more": 0, "eq": 0, "h2more": 0,
        "halftime_available": False,
    }


async def _cached_match_endpoint(match_id, endpoint, max_age=7 * 86400):
    """Lit un endpoint d'un match avec cache long pour les données historiques."""
    key = f"pitch:match:{endpoint}:v1:{match_id}"
    cached = _cache_get(key, max_age)
    if cached is not None:
        return cached
    try:
        data = await _api(f"/matches/{match_id}/{endpoint}")
    except ApiError as exc:
        # Certains matchs n'ont pas de couverture statistiques/événements.
        if exc.status in (404, 403):
            return {}
        raise
    _cache_set(key, data)
    return data


def _num(value):
    if value is None:
        return None
    match = re.search(r"-?\d+(?:[.,]\d+)?", str(value))
    if not match:
        return None
    try:
        return float(match.group(0).replace(',', '.'))
    except ValueError:
        return None


def _stat_period_values(payload):
    """Transforme les périodes de MatchStats en dictionnaire de statistiques."""
    result = {}
    periods = _list_payload(payload, 'periods')
    if not periods and isinstance(payload, list):
        periods = [item for item in payload if isinstance(item, dict)]
    for period in periods:
        label = str(period.get('period', '')).lower().replace('_', '').replace(' ', '')
        target = 'all'
        if any(x in label for x in ('first', '1st', '1h', 'halftime')):
            target = 'first'
        elif any(x in label for x in ('second', '2nd', '2h')):
            target = 'second'
        elif not any(x in label for x in ('full', 'match', 'all', 'total')):
            continue
        values = result.setdefault(target, {'home': {}, 'away': {}})
        for group in period.get('groups', []):
            for item in group.get('items', []):
                key = str(item.get('key') or item.get('title') or '').lower()
                if not key:
                    continue
                values['home'][key] = _num(item.get('home'))
                values['away'][key] = _num(item.get('away'))
    return result


def _event_summary(payload, home_id, away_id):
    events = _list_payload(payload, 'events')
    out = {
        'first_goal_for': {str(home_id): 0, str(away_id): 0},
        'last_goal_for': {str(home_id): 0, str(away_id): 0},
        'first10_goals_for': {str(home_id): 0, str(away_id): 0},
        'first10_conceded': {str(home_id): 0, str(away_id): 0},
        'first_half_goals_for': {str(home_id): 0, str(away_id): 0},
        'second_half_goals_for': {str(home_id): 0, str(away_id): 0},
        'yellow_for': {str(home_id): 0, str(away_id): 0},
        'red_for': {str(home_id): 0, str(away_id): 0},
        'first_card_for': {str(home_id): 0, str(away_id): 0},
        'last_card_for': {str(home_id): 0, str(away_id): 0},
        'first_goal_minute': [],
        'goal_events': [],
    }
    goals = [e for e in events if str(e.get('event_type', '')).lower() in ('goal', 'own_goal', 'penalty')]
    cards = [e for e in events if 'card' in str(e.get('event_type', '')).lower()]
    for e in goals:
        team = str(e.get('team_id') or '')
        minute = int(e.get('minute') or 0)
        if team not in out['first_goal_for']:
            continue
        out['goal_events'].append({'team_id': team, 'minute': minute, 'player': e.get('player') or {}})
        if minute <= 10:
            out['first10_goals_for'][team] += 1
            other = str(away_id) if team == str(home_id) else str(home_id)
            out['first10_conceded'][other] += 1
        if minute <= 45:
            out['first_half_goals_for'][team] += 1
        else:
            out['second_half_goals_for'][team] += 1
    if goals:
        first_team = str(goals[0].get('team_id') or '')
        last_team = str(goals[-1].get('team_id') or '')
        if first_team in out['first_goal_for']:
            out['first_goal_for'][first_team] = 1
        if last_team in out['last_goal_for']:
            out['last_goal_for'][last_team] = 1
        out['first_goal_minute'].append(int(goals[0].get('minute') or 0))
    for e in cards:
        team = str(e.get('team_id') or '')
        if team not in out['yellow_for']:
            continue
        kind = str(e.get('event_type', '')).lower()
        if 'yellow' in kind:
            out['yellow_for'][team] += 1
        if 'red' in kind:
            out['red_for'][team] += 1
    if cards:
        first_card_team = str(cards[0].get('team_id') or '')
        last_card_team = str(cards[-1].get('team_id') or '')
        if first_card_team in out['first_card_for']:
            out['first_card_for'][first_card_team] = 1
        if last_card_team in out['last_card_for']:
            out['last_card_for'][last_card_team] = 1
    return out


def _player_stats_rows(payload):
    return _list_payload(payload, 'players')


def _walk_stats(value, wanted):
    found = []
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).lower() in wanted and isinstance(child, (int, float)):
                found.append(float(child))
            else:
                found.extend(_walk_stats(child, wanted))
    elif isinstance(value, list):
        for child in value:
            found.extend(_walk_stats(child, wanted))
    return found


async def fixture_market_data(match_id, force=False):
    """Données pré-match utiles : compositions et état de confirmation."""
    key = f"pitch:lineups:v1:{match_id}"
    cached = None if force else _cache_get(key, 30 * 60)
    if cached is not None:
        return cached, True
    try:
        data = await _api(f"/matches/{match_id}/lineups")
    except ApiError as exc:
        if exc.status in (404, 403):
            return {}, False
        raise
    _cache_set(key, data)
    return data, False


async def _enrich_form(team_id, matches, base_form, force=False):
    """Agrège corners, cartons, mi-temps et joueurs sur les dix matchs récents."""
    team_id = str(team_id)
    selected = []
    for match in matches:
        if str(match.get('id')) in set(base_form.get('recent_match_ids', [])):
            selected.append(match)
    selected.sort(key=lambda m: _parse_timestamp(m.get('time_utc') or m.get('date')), reverse=True)
    selected = selected[:10]
    totals = {
        'corners_for': [], 'corners_against': [], 'corners_first_for': [], 'corners_first_against': [],
        'corners_second_for': [], 'corners_second_against': [], 'yellow_for': [], 'yellow_against': [],
        'red_for': [], 'red_against': [], 'first_half_for': [], 'first_half_against': [],
        'second_half_for': [], 'second_half_against': [], 'first_goal_for': [],
        'first_goal_against': [], 'last_goal_for': [], 'last_goal_against': [],
        'first10_for': [], 'first10_against': [], 'first_card_for': [], 'last_card_for': [],
        'first_goal_minutes': [],
    }
    player_acc = {}
    stats_n = events_n = players_n = 0
    for match in selected:
        mid = match.get('id')
        if not mid:
            continue
        hid = str((match.get('home_team') or {}).get('id', ''))
        aid = str((match.get('away_team') or {}).get('id', ''))
        is_home = team_id == hid
        stats_data, events_data, players_data = await asyncio.gather(
            _cached_match_endpoint(mid, 'stats'),
            _cached_match_endpoint(mid, 'events'),
            _cached_match_endpoint(mid, 'players'),
        )
        parsed = _stat_period_values(stats_data)
        full = parsed.get('all', {})
        side = 'home' if is_home else 'away'
        opp = 'away' if is_home else 'home'
        def find_stat(side_map, terms):
            for k, v in side_map.items():
                if any(term in k for term in terms) and v is not None:
                    return v
            return None
        corner_for = find_stat(full.get(side, {}), ('corner',))
        corner_against = find_stat(full.get(opp, {}), ('corner',))
        if corner_for is not None and corner_against is not None:
            totals['corners_for'].append(corner_for); totals['corners_against'].append(corner_against); stats_n += 1
        for period_key, own_key, opp_key in (('first','corners_first_for','corners_first_against'),('second','corners_second_for','corners_second_against')):
            period_data = parsed.get(period_key, {})
            own_corner = find_stat(period_data.get(side, {}), ('corner',))
            opp_corner = find_stat(period_data.get(opp, {}), ('corner',))
            if own_corner is not None and opp_corner is not None:
                totals[own_key].append(own_corner); totals[opp_key].append(opp_corner)
        ev = _event_summary(events_data, hid, aid)
        event_list = (events_data or {}).get('events', [])
        if isinstance(events_data, list) or (isinstance(events_data, dict) and 'events' in events_data):
            events_n += 1
            yellow_map, red_map = ev['yellow_for'], ev['red_for']
            own, other = (team_id, aid if is_home else hid)
            totals['yellow_for'].append(yellow_map.get(own, 0)); totals['yellow_against'].append(yellow_map.get(other, 0))
            totals['red_for'].append(red_map.get(own, 0)); totals['red_against'].append(red_map.get(other, 0))
            totals['first_goal_for'].append(ev['first_goal_for'].get(own, 0)); totals['first_goal_against'].append(ev['first_goal_for'].get(other, 0))
            totals['last_goal_for'].append(ev['last_goal_for'].get(own, 0)); totals['last_goal_against'].append(ev['last_goal_for'].get(other, 0))
            totals['first10_for'].append(ev['first10_goals_for'].get(own, 0)); totals['first10_against'].append(ev['first10_conceded'].get(own, 0))
            totals['first_card_for'].append(ev['first_card_for'].get(own, 0)); totals['last_card_for'].append(ev['last_card_for'].get(own, 0))
            totals['first_goal_minutes'].extend(ev['first_goal_minute'])
            # Half goal counts from events, using the documented event minute/period.
            h1_own = ev['first_half_goals_for'].get(own, 0); h1_opp = ev['first_half_goals_for'].get(other, 0)
            h2_own = ev['second_half_goals_for'].get(own, 0); h2_opp = ev['second_half_goals_for'].get(other, 0)
            totals['first_half_for'].append(h1_own); totals['first_half_against'].append(h1_opp)
            totals['second_half_for'].append(h2_own); totals['second_half_against'].append(h2_opp)
        for row in _player_stats_rows(players_data):
            player = row.get('player') or {}
            pid = str(player.get('id') or '')
            if not pid or str(row.get('team_id')) != team_id:
                continue
            acc = player_acc.setdefault(pid, {'id': pid, 'name': player.get('name', 'Joueur'), 'apps': 0, 'goals': 0.0, 'xg': 0.0, 'minutes': 0.0})
            stats = row.get('stats') or {}
            goal_vals = _walk_stats(stats, {'goals', 'goal'})
            xg_vals = _walk_stats(stats, {'expected_goals', 'xg'})
            min_vals = _walk_stats(stats, {'minutes', 'minutes_played'})
            acc['apps'] += 1
            acc['goals'] += max(goal_vals or [0])
            acc['xg'] += max(xg_vals or [0])
            acc['minutes'] += max(min_vals or [90])
            players_n += 1
    mean = lambda k: round(sum(totals[k]) / len(totals[k]), 3) if totals[k] else None
    base_form.update({
        'corners_for': mean('corners_for'), 'corners_against': mean('corners_against'),
        'corners_n': len(totals['corners_for']),
        'corners_first_for': mean('corners_first_for'), 'corners_first_against': mean('corners_first_against'),
        'corners_second_for': mean('corners_second_for'), 'corners_second_against': mean('corners_second_against'),
        'corners_first_n': len(totals['corners_first_for']), 'corners_second_n': len(totals['corners_second_for']),
        'yellow_for': mean('yellow_for'), 'yellow_against': mean('yellow_against'),
        'red_for': mean('red_for'), 'red_against': mean('red_against'),
        'cards_n': len(totals['yellow_for']),
        'first_half_scored': mean('first_half_for'), 'first_half_conceded': mean('first_half_against'),
        'second_half_scored': mean('second_half_for'), 'second_half_conceded': mean('second_half_against'),
        'halftime_n': len(totals['first_half_for']), 'events_n': events_n,
        'first_goal_rate': mean('first_goal_for'), 'first_goal_against_rate': mean('first_goal_against'),
        'last_goal_rate': mean('last_goal_for'), 'last_goal_against_rate': mean('last_goal_against'),
        'first10_scored': mean('first10_for'), 'first10_conceded': mean('first10_against'),
        'first_card_rate': mean('first_card_for'), 'last_card_rate': mean('last_card_for'),
        'first_goal_minute_avg': round(sum(totals['first_goal_minutes'])/len(totals['first_goal_minutes']), 1) if totals['first_goal_minutes'] else None,
        'players': sorted(player_acc.values(), key=lambda x: (x['xg'], x['goals']), reverse=True),
        'player_stats_n': players_n,
    })
    return base_form


def _league_matches_payload(payload):
    """Normalise les réponses PitchAPI de ligue : liste directe ou objet JSON."""
    if isinstance(payload, list):
        rows, league = payload, {}
    elif isinstance(payload, dict):
        league = payload.get("league") or {}
        if not isinstance(league, dict):
            league = {}
        rows = payload.get("matches")
        if rows is None:
            rows = payload.get("data")
        if rows is None:
            rows = payload.get("results")
        if isinstance(rows, dict):
            rows = rows.get("matches") or rows.get("results") or []
        if not isinstance(rows, list):
            rows = []
    else:
        raise ApiError("Format inattendu de la réponse PitchAPI pour les matchs de la compétition.")
    return [row for row in rows if isinstance(row, dict)], league


def _list_payload(payload, key):
    """Accepte les listes directes et les objets {key: [...]} des endpoints."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        rows = payload.get(key, [])
        if isinstance(rows, dict):
            rows = rows.get(key) or rows.get("items") or []
        if isinstance(rows, list):
            return [item for item in rows if isinstance(item, dict)]
    return []


async def team_form(team_id, league_id=None, force=False):
    """Forme des 10 derniers matchs dans la compétition du match analysé."""
    team_id = str(team_id)
    league_id = str(league_id or _team_leagues.get(team_id) or "")
    if not league_id:
        raise ApiError("Compétition introuvable pour cette équipe. Relance d'abord la résolution des matchs.", 404)

    cache_key = f"pitch:form:v3:{league_id}:{team_id}"
    cached = None if force else _cache_get(cache_key, 6 * 3600)
    if cached is not None:
        return cached, True

    # Cache partagé par compétition : une seule récupération des résultats par ligue.
    league_cache_key = f"pitch:league-played:v2:{league_id}"
    data = None if force else _cache_get(league_cache_key, 6 * 3600)
    if data is None:
        data = await _api(f"/leagues/{league_id}/matches", status="played")
        _cache_set(league_cache_key, data)
    matches_data, league = _league_matches_payload(data)
    matches = []
    for match in matches_data:
        home_id = str((match.get("home_team") or {}).get("id", ""))
        away_id = str((match.get("away_team") or {}).get("id", ""))
        if team_id in (home_id, away_id):
            matches.append(match)

    form = _form_stats(team_id, matches)
    form = await _enrich_form(team_id, matches, form, force=force)
    form.update({
        "source": "PitchAPI",
        "historical": False,
        "season": league.get("season"),
        "league_id": league_id,
        "league": league.get("name"),
        "warning": (
            "Statistiques détaillées agrégées à partir des matchs récents ; certains marchés restent indisponibles si PitchAPI ne fournit pas les événements correspondants."
            if form.get("n") else "Aucun résultat récent disponible pour cette équipe dans cette compétition."
        ),
    })
    _cache_set(cache_key, form)
    return form, False
