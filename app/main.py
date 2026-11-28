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
from .analyzer import analyze_matches, build_combo
from .recent_form import enrich_matches_with_recent_form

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
_lock = asyncio.Lock()  # une seule récupération à la fois (Chromium est gourmand)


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
            await enrich_matches_with_recent_form(items)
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


@app.on_event("startup")
async def startup():
    init_db()
    if SERVER_SCRAPE:
        asyncio.create_task(_auto_loop())


@app.get("/")
async def home():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
async def status():
    return {"name": APP_NAME, "source": WINNER_UPCOMING_URL, "last_run": latest_run(),
            "interval_minutes": SCRAPE_INTERVAL_MINUTES,
            "server_time": datetime.now(timezone.utc).isoformat()}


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
    selection: str = Field(max_length=90)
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
        await enrich_matches_with_recent_form(items)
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
    """Génère un pronostic principal après analyse des cotes et, si configuré, des 10 derniers matchs."""
    items = [x.model_dump() for x in payload.matches]
    await enrich_matches_with_recent_form(items)
    items = analyze_matches(items)
    return {"count": len(items), "matches": items, "combo": build_combo(items)}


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
