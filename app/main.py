import asyncio
from datetime import datetime, timezone
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from .config import APP_NAME, WINNER_UPCOMING_URL, SCRAPE_INTERVAL_MINUTES
from .database import init_db, save_matches, get_matches, log_run, latest_run
from .scraper import scrape_winner
from .analyzer import analyze_matches

app = FastAPI(title=APP_NAME, version="1.0.0")
STATIC_DIR = Path(__file__).parent / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True) # Crée le dossier s'il n'existe pas
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
@app.on_event("startup")
async def startup():
    init_db()

@app.get("/")
async def home():
    return FileResponse(STATIC_DIR / "index.html")

@app.get("/api/status")
async def status():
    return {
        "name": APP_NAME,
        "source": WINNER_UPCOMING_URL,
        "last_run": latest_run(),
        "interval_minutes": SCRAPE_INTERVAL_MINUTES,
        "server_time": datetime.now(timezone.utc).isoformat()
    }

@app.get("/api/matches")
async def matches():
    return {"matches": get_matches(), "count": len(get_matches())}

@app.post("/api/scrape")
async def scrape():
    try:
        items, title, final_url = await scrape_winner()
        items = analyze_matches(items)
        save_matches(items)
        log_run("success" if items else "empty", len(items),
                f"Page: {title} | URL: {final_url}. Matchs détectés: {len(items)}")
        return {"ok": True, "count": len(items), "matches": items,
                "message": f"{len(items)} match(s) détecté(s) sur Winner.bet." if items
                else "Aucun match n'a été extrait. Consulte /api/debug-info et ajuste les sélecteurs."}
    except Exception as exc:
        log_run("error", 0, str(exc))
        raise HTTPException(status_code=502, detail=f"Échec de récupération Winner.bet : {exc}")

@app.get("/api/debug-info")
async def debug_info():
    try:
        from playwright.async_api import async_playwright
        from .config import HEADLESS, PAGE_TIMEOUT_MS, NAVIGATION_WAIT_MS
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=HEADLESS)
            page = await browser.new_page(locale="en-US", timezone_id="Africa/Kinshasa")
            await page.goto(WINNER_UPCOMING_URL, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
            await page.wait_for_timeout(NAVIGATION_WAIT_MS)
            body = await page.locator("body").inner_text()
            result = {"title": await page.title(), "url": page.url, "body_excerpt": body[:12000]}
            await browser.close()
            return result
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))

@app.get("/health")
async def health():
    return {"status": "ok"}
