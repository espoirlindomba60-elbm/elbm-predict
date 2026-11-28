import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from .config import DATABASE_PATH

def connect():
    Path(DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DATABASE_PATH, timeout=30)
    con.execute("PRAGMA journal_mode=WAL")
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with connect() as con:
        con.execute('''
            CREATE TABLE IF NOT EXISTS matches (
                id TEXT PRIMARY KEY,
                home TEXT NOT NULL,
                away TEXT NOT NULL,
                competition TEXT DEFAULT '',
                kickoff TEXT DEFAULT '',
                source_url TEXT DEFAULT '',
                markets_json TEXT NOT NULL DEFAULT '[]',
                best_pick_json TEXT,
                scraped_at TEXT NOT NULL
            )
        ''')
        con.execute('''
            CREATE TABLE IF NOT EXISTS scrape_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                status TEXT NOT NULL,
                matches_count INTEGER DEFAULT 0,
                message TEXT DEFAULT ''
            )
        ''')

def _init_history(con):
    con.execute('''
        CREATE TABLE IF NOT EXISTS odds_history (
            match_id TEXT NOT NULL, market TEXT NOT NULL, selection TEXT NOT NULL,
            odds REAL NOT NULL, scraped_at TEXT NOT NULL
        )
    ''')
    con.execute("CREATE INDEX IF NOT EXISTS idx_hist ON odds_history(match_id, scraped_at)")

def save_history(matches):
    """Enregistre un instantané des cotes pour détecter leur évolution."""
    now = datetime.now(timezone.utc).isoformat()
    rows = [(m["id"], x["market"], x["selection"], float(x["odds"]), now)
            for m in matches for x in m.get("markets", [])]
    with connect() as con:
        _init_history(con)
        con.executemany("INSERT INTO odds_history VALUES (?,?,?,?,?)", rows)

def previous_odds(match_ids):
    """Première cote connue sur les dernières 24 h, par match et par sélection."""
    since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    out = {}
    with connect() as con:
        _init_history(con)
        for mid in match_ids:
            rows = con.execute(
                "SELECT market, selection, odds FROM odds_history "
                "WHERE match_id=? AND scraped_at>=? ORDER BY scraped_at ASC", (mid, since)).fetchall()
            d = {}
            for r in rows:
                d.setdefault(f"{r['market']}|{r['selection']}", r["odds"])
            out[mid] = d
    return out

def purge_old():
    """Supprime les matchs d'hier et l'historique ancien."""
    now = datetime.now(timezone.utc)
    with connect() as con:
        _init_history(con)
        con.execute("DELETE FROM matches WHERE scraped_at < ?", ((now - timedelta(hours=30)).isoformat(),))
        con.execute("DELETE FROM odds_history WHERE scraped_at < ?", ((now - timedelta(days=3)).isoformat(),))

def save_matches(matches):
    now = datetime.now(timezone.utc).isoformat()
    with connect() as con:
        for m in matches:
            con.execute('''
                INSERT INTO matches
                (id, home, away, competition, kickoff, source_url, markets_json, best_pick_json, scraped_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                  home=excluded.home, away=excluded.away,
                  competition=excluded.competition, kickoff=excluded.kickoff,
                  source_url=excluded.source_url, markets_json=excluded.markets_json,
                  best_pick_json=excluded.best_pick_json, scraped_at=excluded.scraped_at
            ''', (
                m["id"], m["home"], m["away"], m.get("competition",""),
                m.get("kickoff",""), m.get("source_url",""),
                json.dumps(m.get("markets", []), ensure_ascii=False),
                json.dumps(m.get("best_pick"), ensure_ascii=False) if m.get("best_pick") else None,
                now
            ))

def get_matches():
    with connect() as con:
        rows = con.execute("SELECT * FROM matches ORDER BY kickoff ASC, home ASC").fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["markets"] = json.loads(item.pop("markets_json") or "[]")
        item["best_pick"] = json.loads(item.pop("best_pick_json")) if item.get("best_pick_json") else None
        result.append(item)
    return result

def log_run(status, count=0, message=""):
    now = datetime.now(timezone.utc).isoformat()
    with connect() as con:
        con.execute(
            "INSERT INTO scrape_runs(started_at, finished_at, status, matches_count, message) VALUES(?,?,?,?,?)",
            (now, now, status, count, message[:1500])
        )

def latest_run():
    with connect() as con:
        row = con.execute("SELECT * FROM scrape_runs ORDER BY id DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def remove_missing(ids):
    """Retire les matchs absents de la dernière liste complète (terminés ou disparus)."""
    keep = set(ids)
    with connect() as con:
        stale = [r[0] for r in con.execute("SELECT id FROM matches").fetchall() if r[0] not in keep]
        con.executemany("DELETE FROM matches WHERE id = ?", [(i,) for i in stale])
