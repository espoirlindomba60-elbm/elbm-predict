import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from .config import DATABASE_PATH

def connect():
    Path(DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DATABASE_PATH)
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
                        
