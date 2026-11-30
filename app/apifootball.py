"""Forme des 10 derniers matchs de chaque club via API-Football (clé dans la variable API_FOOTBALL_KEY)."""
import asyncio
import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from difflib import SequenceMatcher
from zoneinfo import ZoneInfo

from .database import connect

BASE = "https://v3.football.api-sports.io"
TZ = os.getenv("API_FOOTBALL_TZ", "Africa/Kinshasa")
MIN_GAP = float(os.getenv("API_FOOTBALL_MIN_GAP", "6.5"))   # offre gratuite : 10 appels par minute
_gate = asyncio.Lock()
_last = [0.0]
_last_ok = [True]   # False dès que l'offre refuse le paramètre « last »


class ApiError(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.message, self.status = message, status


# ---------- appels HTTP (sans dépendance supplémentaire) ----------
def _http(path, params, key):
    url = f"{BASE}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"x-apisports-key": key, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise ApiError("Limite d'appels API-Football atteinte. Réessaie dans une minute ou demain.", 429)
        if exc.code in (401, 403):
            raise ApiError("Clé API-Football refusée. Vérifie la variable API_FOOTBALL_KEY.", 503)
        raise ApiError(f"API-Football a répondu avec l'erreur {exc.code}.")
    except Exception:
        raise ApiError("Impossible de joindre API-Football pour le moment.")


async def _api(path, **params):
    key = os.getenv("API_FOOTBALL_KEY", "").strip()
    if not key:
        raise ApiError("La clé API-Football n'est pas configurée sur le serveur (variable API_FOOTBALL_KEY).", 503)
    async with _gate:                       # respecte la limite par minute
        wait = MIN_GAP - (time.monotonic() - _last[0])
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            data = await asyncio.to_thread(_http, path, params, key)
        finally:
            _last[0] = time.monotonic()
    errors = data.get("errors")
    if errors:
        msg = " ".join(errors.values()) if isinstance(errors, dict) else str(errors)
        if "request limit" in msg.lower():
            raise ApiError("Quota quotidien API-Football atteint (100 appels par jour en offre gratuite).", 429)
        raise ApiError(f"API-Football a refusé la demande : {msg[:200]}")
    return data


# ---------- cache SQLite (économise le quota) ----------
def _cache_get(key, max_age):
    with connect() as con:
        con.execute("CREATE TABLE IF NOT EXISTS api_cache (key TEXT PRIMARY KEY, fetched_at REAL NOT NULL, payload TEXT NOT NULL)")
        r = con.execute("SELECT fetched_at, payload FROM api_cache WHERE key = ?", (key,)).fetchone()
    return json.loads(r[1]) if r and time.time() - r[0] <= max_age else None


def _cache_set(key, obj):
    with connect() as con:
        con.execute("CREATE TABLE IF NOT EXISTS api_cache (key TEXT PRIMARY KEY, fetched_at REAL NOT NULL, payload TEXT NOT NULL)")
        con.execute("INSERT OR REPLACE INTO api_cache VALUES (?, ?, ?)", (key, time.time(), json.dumps(obj)))


# ---------- rapprochement des noms (Winner.bet en français ↔ API-Football en anglais) ----------
STOP = {"fc", "cf", "sc", "ac", "as", "afc", "ville", "de", "du", "la", "le", "des", "d", "city", "club", "sv", "fk", "sk", "bk", "1", "ii"}
FR2EN = {"dresde": "dresden", "cologne": "koln", "munich": "munchen", "diamants": "diamonds", "rouges": "red", "naples": "napoli",
         "seville": "sevilla", "lisbonne": "lisbon", "bale": "basel", "vienne": "wien", "copenhague": "copenhagen",
         "bruxelles": "brussels", "moscou": "moscow", "athenes": "athens", "milan": "milan", "turin": "torino"}
COUNTRY = {"allemagne": "germany", "angleterre": "england", "espagne": "spain", "italie": "italy", "turquie": "turkey",
           "japon": "japan", "republique de coree": "south korea", "coree du sud": "south korea", "pays bas": "netherlands",
           "belgique": "belgium", "ecosse": "scotland", "bresil": "brazil", "etats unis": "usa", "mexique": "mexico",
           "suisse": "switzerland", "grece": "greece", "russie": "russia", "pologne": "poland", "autriche": "austria",
           "danemark": "denmark", "suede": "sweden", "norvege": "norway", "maroc": "morocco", "egypte": "egypt",
           "algerie": "algeria", "tunisie": "tunisia", "chine": "china", "arabie saoudite": "saudi arabia",
           "republique tcheque": "czech republic", "croatie": "croatia", "roumanie": "romania", "hongrie": "hungary"}


def _plain(s):
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return re.sub(r"[^a-z0-9 ]", " ", "".join(c for c in s if not unicodedata.combining(c)))


def _tok(name):
    toks = [FR2EN.get(t, t) for t in _plain(name).split() if t not in STOP]
    return toks or _plain(name).split()


def _sim(a, b):
    ta, tb = _tok(a), _tok(b)
    if not ta or not tb:
        return 0.0
    full = SequenceMatcher(None, " ".join(ta), " ".join(tb)).ratio()
    avg = lambda x, y: sum(max(SequenceMatcher(None, i, j).ratio() for j in y) for i in x) / len(x)
    return max(full, (avg(ta, tb) + avg(tb, ta)) / 2)


def _country(competition):
    head = _plain((competition or "").split(" - ")[0]).strip()
    head = " ".join(head.split())
    return COUNTRY.get(head, head)


def match_fixture(fixtures, home, away, competition=""):
    """Trouve le match de l'API qui correspond à (domicile, extérieur) ; (None, score) si doute.
    Retourne (match, score, inversé) : inversé = True si l'API a les deux clubs dans l'ordre contraire."""
    ctry, best, best_s, best_sw = _country(competition), None, 0.0, False
    for f in fixtures:
        s1 = (_sim(home, f["home"]) + _sim(away, f["away"])) / 2
        s2 = (_sim(home, f["away"]) + _sim(away, f["home"])) / 2 - 0.05
        s, sw = (s1, False) if s1 >= s2 else (s2, True)
        if ctry and " ".join(_plain(f.get("country", "")).replace("-", " ").split()) == ctry:
            s += 0.06
        if s > best_s:
            best, best_s, best_sw = f, s, sw
    return (best, best_s, best_sw) if best and best_s >= 0.62 else (None, best_s, False)


# ---------- données ----------
async def day_fixtures(date):
    key = f"day:{date}:{TZ}"
    cached = _cache_get(key, 3 * 3600)
    if cached is not None:
        return cached, True
    data = await _api("/fixtures", date=date, timezone=TZ)
    out = [{"id": f["fixture"]["id"], "hid": f["teams"]["home"]["id"], "home": f["teams"]["home"]["name"],
            "aid": f["teams"]["away"]["id"], "away": f["teams"]["away"]["name"],
            "country": f["league"].get("country") or "", "league": f["league"].get("name") or ""}
           for f in data.get("response", [])]
    _cache_set(key, out)
    return out, False


def _stats(team_id, fixtures):
    rows = []
    for f in fixtures:
        if f["fixture"]["status"]["short"] not in ("FT", "AET", "PEN"):
            continue
        ft = f["score"].get("fulltime") or {}
        gh = ft.get("home") if ft.get("home") is not None else f["goals"]["home"]
        ga = ft.get("away") if ft.get("away") is not None else f["goals"]["away"]
        if gh is None or ga is None:
            continue
        gf, gc = (gh, ga) if f["teams"]["home"]["id"] == team_id else (ga, gh)
        ht = f["score"].get("halftime") or {}
        h1 = ht["home"] + ht["away"] if ht.get("home") is not None and ht.get("away") is not None else None
        rows.append({"ts": f["fixture"]["timestamp"], "gf": gf, "gc": gc, "tot": gh + ga, "h1": h1})
    rows = sorted(rows, key=lambda r: r["ts"], reverse=True)[:10]
    n = len(rows)
    if not n:
        return {"n": 0}
    avg = lambda xs: round(sum(xs) / len(xs), 3)
    w = sum(r["gf"] > r["gc"] for r in rows)
    d = sum(r["gf"] == r["gc"] for r in rows)
    hr = [r for r in rows if r["h1"] is not None]
    h1s, h2s = [r["h1"] for r in hr], [r["tot"] - r["h1"] for r in hr]
    return {
        "n": n, "wins": w, "draws": d, "losses": n - w - d,
        "results": "".join("V" if r["gf"] > r["gc"] else "N" if r["gf"] == r["gc"] else "D" for r in rows),
        "ppg": round((3 * w + d) / n, 3),
        "scored": avg([r["gf"] for r in rows]), "conceded": avg([r["gc"] for r in rows]), "total": avg([r["tot"] for r in rows]),
        "btts": avg([r["gf"] > 0 and r["gc"] > 0 for r in rows]),
        "over15": avg([r["tot"] > 1.5 for r in rows]), "over25": avg([r["tot"] > 2.5 for r in rows]), "over35": avg([r["tot"] > 3.5 for r in rows]),
        "clean": avg([r["gc"] == 0 for r in rows]), "failed": avg([r["gf"] == 0 for r in rows]),
        "hn": len(hr),
        "h1": avg(h1s) if hr else 0, "h2": avg(h2s) if hr else 0,
        "h1more": avg([a > b for a, b in zip(h1s, h2s)]) if hr else 0,
        "eq": avg([a == b for a, b in zip(h1s, h2s)]) if hr else 0,
        "h2more": avg([a < b for a, b in zip(h1s, h2s)]) if hr else 0,
    }


async def team_form(team_id):
    key = f"form:{team_id}"
    cached = _cache_get(key, 12 * 3600)
    if cached is not None:
        return cached, True
    data = None
    if _last_ok[0]:
        try:
            data = await _api("/fixtures", team=team_id, last=10, timezone=TZ)
        except ApiError as exc:
            if "last parameter" not in exc.message.lower():
                raise
            _last_ok[0] = False             # forfait gratuit : on n'insiste plus avec « last »
    if data is None:                        # secours : tous les matchs terminés de la saison, on garde les 10 derniers
        now = datetime.now(ZoneInfo(TZ))
        season = now.year if now.month >= 7 else now.year - 1
        data = await _api("/fixtures", team=team_id, season=season, status="FT-AET-PEN", timezone=TZ)
    form = _stats(team_id, data.get("response", []))
    _cache_set(key, form)
    return form, False
