import asyncio
import hmac
import os
from datetime import datetime, timezone
from pathlib import Path
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from .config import APP_NAME, WINNER_UPCOMING_URL, SCRAPE_INTERVAL_MINUTES
from .database import (init_db, save_matches, get_matches, log_run, latest_run,
                       save_history, previous_odds, purge_old, remove_missing)
from .scraper import scrape_winner, launch_browser
from .pageparser import parse_body_text
from .pitchapi import day_fixtures, local_day_fixtures, team_form, match_fixture, fixture_market_data, ApiError, TZ
from .daily_predictions import analyze_daily_fixture
from zoneinfo import ZoneInfo
from .analyzer import analyze_matches, build_combo

app = FastAPI(title=APP_NAME, version="2.0.0")
STATIC_DIR = Path(__file__).parent / "static"
@app.exception_handler(Exception)
async def any_error(request, exc):
    return JSONResponse({"detail": "Service momentanément indisponible. Réessaie dans un instant."},
                        status_code=500)


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.add_middleware(CORSMiddleware, allow_origins=["https://winner.bet", "https://www.winner.bet"],
                   allow_methods=["POST"], allow_headers=["Content-Type", "X-API-Key"])
SERVER_SCRAPE = os.getenv("SERVER_SCRAPE", "true" if os.getenv("PROXY_SERVER") else "false").lower() == "true"
_lock = asyncio.Lock()  # ancienne récupération Winner.bet, conservée pour compatibilité
_daily_lock = asyncio.Lock()
_daily_cache = {"date": None, "updated_at": None, "matches": [], "from_cache": False, "error": None}


def safe_matches():
    try:
        return get_matches()
    except Exception:
        return []


async def run_scrape():
    """Ne lève jamais d'exception. Retourne None (échec), [] (aucun match) ou la liste."""
    async with _lock:
        try:
            items, title, final_url = await scrape_winner()
        except Exception as exc:
            log_run("error", 0, str(exc))
            return None
        if not items:
            log_run("empty", 0, f"Page: {title} | URL: {final_url}. Aucun match détecté.")
            return []
        try:
            items = analyze_matches(items, previous_odds([i["id"] for i in items]))
            save_matches(items)
            save_history(items)
            purge_old()
            log_run("success", len(items), f"Page: {title} | URL: {final_url}. Matchs: {len(items)}")
            return items
        except Exception as exc:
            log_run("error", 0, f"Sauvegarde: {exc}")
            return None


async def _auto_loop():
    await asyncio.sleep(10)
    while True:
        try:
            await run_scrape()
        except Exception as exc:
            log_run("error", 0, str(exc))
        await asyncio.sleep(max(1, SCRAPE_INTERVAL_MINUTES) * 60)


async def _refresh_daily(force=False):
    """Récupère automatiquement les matchs du jour et calcule les marchés disponibles."""
    async with _daily_lock:
        if not os.getenv("PITCHAPI_API_KEY", "").strip():
            raise HTTPException(status_code=503, detail="Configure PITCHAPI_API_KEY dans Railway > Variables.")
        try:
            fixtures, fixtures_cached, local_date = await local_day_fixtures(force=force)
            analyzed = []
            for fixture in fixtures:
                status = str(fixture.get("status", "")).lower()
                if any(word in status for word in ("finished", "cancelled", "postponed", "abandoned")):
                    continue
                league_id = fixture.get("league_id")
                if not league_id:
                    continue
                home_result, away_result = await asyncio.gather(
                    team_form(fixture["hid"], league_id, force=force),
                    team_form(fixture["aid"], league_id, force=force),
                    return_exceptions=True,
                )
                if isinstance(home_result, Exception) or isinstance(away_result, Exception):
                    error = home_result if isinstance(home_result, Exception) else away_result
                    item = {
                        "id": fixture["id"], "home": fixture["home"], "away": fixture["away"],
                        "competition": fixture.get("league", "Football"),
                        "kickoff": fixture.get("kickoff", ""), "status": status,
                        "source": "PitchAPI", "groups": [], "best_pick": None,
                        "data_error": str(error)[:240],
                    }
                else:
                    home_form, home_cached = home_result
                    away_form, away_cached = away_result
                    lineups, lineups_cached = await fixture_market_data(fixture["id"], force=force)
                    item = analyze_daily_fixture(fixture, home_form, away_form, market_data={"lineups": lineups})
                    item["forms_cached"] = bool(home_cached and away_cached)
                    item["lineups_cached"] = bool(lineups_cached)
                analyzed.append(item)
            _daily_cache.update({
                "date": local_date,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "matches": analyzed,
                "from_cache": fixtures_cached,
                "error": None,
            })
            log_run("success", len(analyzed), f"PitchAPI : {len(analyzed)} match(s) analysé(s) pour {local_date}.")
            return dict(_daily_cache)
        except ApiError as exc:
            _daily_cache["error"] = exc.message
            log_run("error", 0, f"PitchAPI : {exc.message}")
            raise HTTPException(status_code=exc.status, detail=exc.message)
        except HTTPException:
            raise
        except Exception as exc:
            _daily_cache["error"] = str(exc)[:300]
            log_run("error", 0, f"PitchAPI : {str(exc)[:300]}")
            raise HTTPException(status_code=502, detail="Impossible de récupérer les matchs PitchAPI pour le moment.")


async def _daily_auto_loop():
    await asyncio.sleep(8)
    interval = max(10, int(os.getenv("DAILY_REFRESH_MINUTES", "30"))) * 60
    while True:
        try:
            await _refresh_daily(force=False)
        except Exception:
            pass
        await asyncio.sleep(interval)


@app.on_event("startup")
async def startup():
    init_db()
    if os.getenv("PITCHAPI_API_KEY", "").strip():
        asyncio.create_task(_daily_auto_loop())


@app.get("/")
async def home():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
async def status():
    return {"name": APP_NAME, "source": "PitchAPI", "last_run": latest_run(),
            "interval_minutes": int(os.getenv("DAILY_REFRESH_MINUTES", "30")),
            "server_time": datetime.now(timezone.utc).isoformat(),
            "daily_updated_at": _daily_cache.get("updated_at")}


@app.get("/api/daily")
async def daily_matches():
    """Renvoie les rencontres et les pronostics du jour, actualisés automatiquement."""
    local_date = datetime.now(ZoneInfo(TZ)).date().isoformat()
    updated = _daily_cache.get("updated_at")
    if _daily_cache.get("date") == local_date and updated:
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(updated)).total_seconds()
        except Exception:
            age = 10**9
        if age < max(5, int(os.getenv("DAILY_REFRESH_MINUTES", "30"))) * 60:
            return dict(_daily_cache)
    return await _refresh_daily(force=False)


@app.post("/api/daily/refresh")
async def refresh_daily():
    """Force la récupération du calendrier et des statistiques PitchAPI."""
    return await _refresh_daily(force=True)


@app.get("/api/matches")
async def matches():
    items = safe_matches()
    try:
        combo = build_combo(items)
    except Exception:
        combo = None
    return {"matches": items, "count": len(items), "combo": combo}


class Odd(BaseModel):
    market: str = Field(max_length=90)
    selection: str = Field(max_length=200)
    odds: float = Field(ge=1.01, le=1000)


class MatchIn(BaseModel):
    id: str = Field(max_length=40)
    home: str = Field(max_length=70)
    away: str = Field(max_length=70)
    competition: str = Field(default="", max_length=120)
    kickoff: str = Field(default="", max_length=40)
    source_url: str = Field(default="", max_length=300)
    markets: list[Odd] = Field(max_length=60)


class ParsePayload(BaseModel):
    text: str = Field(max_length=800_000)


class ImportPayload(BaseModel):
    matches: list[MatchIn] = Field(max_length=1500)


def _check_key(x_api_key):
    key = os.getenv("IMPORT_KEY", "")
    if not key or not hmac.compare_digest(x_api_key.encode(), key.encode()):
        raise HTTPException(status_code=401, detail="Clé invalide")


async def _ingest(items, source):
    async with _lock:
        items = analyze_matches(items, previous_odds([i["id"] for i in items]))
        save_matches(items)
        save_history(items)
        if len(items) >= 15:  # liste assez complète : on retire les matchs disparus
            remove_missing([i["id"] for i in items])
        purge_old()
        log_run("success", len(items), source)


@app.post("/api/parse")
async def parse_page(payload: ParsePayload):
    """Lit le texte copié depuis Winner.bet et retourne les matchs reconnus (rien n'est enregistré)."""
    items = parse_body_text(payload.text, "")
    return {"count": len(items), "matches": items}


@app.post("/api/analyze")
async def analyze(payload: ImportPayload):
    """Génère les pronostics des matchs envoyés par le navigateur (sans les enregistrer)."""
    items = analyze_matches([x.model_dump() for x in payload.matches])
    return {"count": len(items), "matches": items, "combo": build_combo(items)}


class MatchRef(BaseModel):
    id: str = Field(max_length=400)
    home: str = Field(max_length=70)
    away: str = Field(max_length=70)
    competition: str = Field(default="", max_length=120)


class ResolvePayload(BaseModel):
    matches: list[MatchRef] = Field(max_length=300)


@app.post("/api/forms/resolve")
async def forms_resolve(payload: ResolvePayload):
    """Associe les matchs Winner.bet aux fixtures PitchAPI et conserve l'identifiant de compétition."""
    try:
        date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        fixtures, _ = await day_fixtures(date)
    except ApiError as e:
        raise HTTPException(status_code=e.status, detail=e.message)
    resolved = {}
    for mt in payload.matches:
        f, score, swapped = match_fixture(fixtures, mt.home, mt.away, mt.competition)
        if f:
            hid, aid = (f["aid"], f["hid"]) if swapped else (f["hid"], f["aid"])
            resolved[mt.id] = {"home_id": hid, "away_id": aid, "league_id": f["league_id"],
                               "score": round(score, 2), "api": f"{f['home']} - {f['away']}",
                               "competition": f["league"]}
    return {"date": date, "fixtures": len(fixtures), "resolved": resolved}


@app.get("/api/forms/team")
async def forms_team(id: str, league_id: str | None = None):
    """Statistiques des 10 derniers matchs du club dans sa compétition actuelle."""
    try:
        form, cached = await team_form(id, league_id)
    except ApiError as e:
        raise HTTPException(status_code=e.status, detail=e.message)
    return {
        "id": id,
        "cached": cached,
        "form": form,
        "message": form.get("warning"),
        "historical": form.get("historical", False),
        "season": form.get("season"),
        "source": "PitchAPI"
    }


@app.post("/api/scrape")
async def scrape():
    if not SERVER_SCRAPE:
        current = safe_matches()
        return {"ok": True, "count": len(current), "matches": current, "combo": build_combo(current),
                "message": "Récupération automatique désactivée : ouvre Winner.bet, copie le texte de la page et colle-le dans la zone prévue."}
    items = await run_scrape()
    current = safe_matches()
    if items:
        msg = f"{len(items)} match(s) détecté(s) sur Winner.bet."
    elif items is None:
        msg = "Mise à jour impossible pour le moment : les derniers matchs enregistrés restent affichés."
    else:
        msg = "Aucun match trouvé pour le moment. Réessaie un peu plus tard."
    try:
        combo = build_combo(current)
    except Exception:
        combo = None
    return {"ok": bool(items), "count": len(current), "matches": current, "combo": combo, "message": msg}


@app.get("/api/debug-info")
async def debug_info():
    try:
        from playwright.async_api import async_playwright
        from .config import PAGE_TIMEOUT_MS, NAVIGATION_WAIT_MS
        async with async_playwright() as p:
            browser = await launch_browser(p)
            page = await browser.new_page(locale="en-US", timezone_id="Africa/Kinshasa")
            await page.goto(WINNER_UPCOMING_URL, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
            await page.wait_for_timeout(NAVIGATION_WAIT_MS)
            body = await page.locator("body").inner_text()
            result = {"title": await page.title(), "url": page.url, "body_excerpt": body[:12000]}
            await browser.close()
            return result
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/debug-json")
async def debug_json(chars: int = 1500):
    """Liste les données JSON chargées par la page Winner.bet (les plus utiles en premier)."""
    chars = max(300, min(chars, 6000))
    try:
        from playwright.async_api import async_playwright
        from .config import PAGE_TIMEOUT_MS, NAVIGATION_WAIT_MS
        captured = []

        async def on_response(resp):
            try:
                if "json" not in resp.headers.get("content-type", "").lower():
                    return
                body = await resp.text()
                low = body.lower()
                score = sum(k in low for k in ("odds", "outcome", "home", "away", "competitor",
                                               "event", "market", "team", "price"))
                captured.append({"url": resp.url, "status": resp.status, "size": len(body),
                                 "score": score, "body": body})
            except Exception:
                pass

        async with _lock:
            async with async_playwright() as p:
                browser = await launch_browser(p)
                page = await browser.new_page(locale="en-US", timezone_id="Africa/Kinshasa",
                                              viewport={"width": 1366, "height": 900})
                page.on("response", on_response)
                await page.goto(WINNER_UPCOMING_URL, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
                await page.wait_for_timeout(NAVIGATION_WAIT_MS + 6000)
                await browser.close()
        captured.sort(key=lambda c: (c["score"], c["size"]), reverse=True)
        return {"total_json_responses": len(captured),
                "top": [{"url": c["url"], "status": c["status"], "size": c["size"],
                         "score": c["score"], "extrait": c["body"][:chars]} for c in captured[:8]]}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)[:300])


@app.get("/api/debug-ip")
async def debug_ip():
    """Montre l'adresse IP et le pays vus par Internet depuis le navigateur du serveur (proxy/VPN compris)."""
    try:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser = await launch_browser(p)
            page = await browser.new_page()
            await page.goto("https://ipinfo.io/json", timeout=45000)
            text = await page.inner_text("body")
            await browser.close()
        return {"ip_info": text[:600]}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)[:300])


@app.get("/health")
async def health():
    return {"status": "ok"}
