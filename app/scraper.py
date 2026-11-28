import asyncio
import hashlib
import re
from datetime import datetime
from zoneinfo import ZoneInfo
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeout
from .config import (
    WINNER_UPCOMING_URL, HEADLESS, PAGE_TIMEOUT_MS, NAVIGATION_WAIT_MS,
    EVENT_CARD_SELECTOR, SOCCER_BUTTON_SELECTOR
)

ODD_RE = re.compile(r'(?<![\w])([1-9]\d{0,2}[.,]\d{1,3})(?![\w])')
VS_RE = re.compile(r'(.+?)\s+(?:vs?\.?|v\.?|[-–—])\s+(.+)', re.I)
TIME_RE = re.compile(r'\b(?:[01]?\d|2[0-3]):[0-5]\d\b')
DATE_RE = re.compile(r'\b(\d{4}-\d{2}-\d{2}|\d{1,2}[/. -]\d{1,2}[/. -]\d{4})\b')

def _valid_odd(value):
    try:
        n = float(value.replace(",", "."))
        return 1.01 <= n <= 1000
    except ValueError:
        return False

def _is_today(lines):
    # Ne conserve que les événements explicitement datés d'aujourd'hui à Kinshasa.
    today = datetime.now(ZoneInfo("Africa/Kinshasa")).date()
    joined = " ".join(lines).lower()
    if any(word in joined for word in ("today", "aujourd'hui", "today's")):
        return True
    match = DATE_RE.search(joined)
    if not match:
        return False
    value = match.group(1)
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(value, fmt).date() == today
        except ValueError:
            continue
    return False

def _parse_card(text, source_url):
    lines = [re.sub(r'\s+', ' ', x).strip() for x in text.splitlines() if x.strip()]
    if not lines or not _is_today(lines):
        return None
    odds = []
    for line in lines:
        for value in ODD_RE.findall(line):
            if _valid_odd(value):
                odds.append((line, value.replace(",", ".")))
    if len(odds) < 2:
        return None

    teams = None
    for line in lines[:12]:
        m = VS_RE.search(line)
        if m:
            a, b = m.group(1).strip(" -|"), m.group(2).strip(" -|")
            if 2 <= len(a) <= 70 and 2 <= len(b) <= 70:
                teams = (a, b)
                break

    # Les interfaces de paris n'affichent pas toutes "vs" : fallback sur les lignes voisines.
    if not teams:
        candidates = [x for x in lines if len(x) > 2 and not ODD_RE.search(x)]
        candidates = [x for x in candidates if not TIME_RE.search(x) and len(x) < 90]
        if len(candidates) >= 2:
            teams = (candidates[-2], candidates[-1])
    if not teams:
        return None

    competition = lines[0] if len(lines[0]) < 100 else ""
    kickoff = next((TIME_RE.search(x).group(0) for x in lines if TIME_RE.search(x)), "")
    markets = []
    current_market = "Cotes principales"
    for line in lines:
        low = line.lower()
        if any(k in low for k in ["1x2", "match result", "full time", "double chance",
                                   "over/under", "total goals", "both teams", "gg/ng",
                                   "half time", "handicap", "corners", "goals"]):
            current_market = line[:90]
        for value in ODD_RE.findall(line):
            v = value.replace(",", ".")
            if _valid_odd(v):
                selection = line.replace(value, "").strip(" -:|")
                if not selection or len(selection) > 90:
                    selection = "Issue"
                markets.append({"market": current_market, "selection": selection, "odds": v})

    # Évite de conserver des cotes strictement dupliquées dans le même marché.
    unique, seen = [], set()
    for item in markets:
        key = (item["market"], item["selection"], item["odds"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    if len(unique) < 2:
        return None

    home, away = teams
    key = hashlib.sha1(f"{home}|{away}|{kickoff}|{competition}".encode()).hexdigest()[:16]
    return {
        "id": key, "home": home, "away": away, "competition": competition,
        "kickoff": kickoff, "source_url": source_url, "markets": unique,
        "raw_excerpt": "\\n".join(lines[:18])
    }

async def _scrape_once():
    """Lit les éléments visibles du site public avec un vrai navigateur Playwright."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"])
        page = await browser.new_page(locale="en-US", timezone_id="Africa/Kinshasa",
                                      viewport={"width": 1366, "height": 900},
                                      user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36")
        try:
            await page.goto(WINNER_UPCOMING_URL, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
            await page.wait_for_timeout(NAVIGATION_WAIT_MS)

            # Cliquer sur Football/Soccer si le filtre est visible.
            if SOCCER_BUTTON_SELECTOR:
                try:
                    await page.locator(SOCCER_BUTTON_SELECTOR).first.click(timeout=5000)
                    await page.wait_for_timeout(2500)
                except Exception:
                    pass
            else:
                for label in ("SOCCER", "FOOTBALL"):
                    try:
                        loc = page.get_by_text(re.compile(rf"^{label}(?:\\s*\\(\\d+\\))?$", re.I)).first
                        await loc.click(timeout=2500)
                        await page.wait_for_timeout(2000)
                        break
                    except Exception:
                        continue

            # Fermer les bandeaux de consentement lorsqu'un bouton explicite existe.
            for label in ("Accept all", "Accept", "I agree", "OK"):
                try:
                    await page.get_by_role("button", name=re.compile(label, re.I)).first.click(timeout=700)
                except Exception:
                    pass

            await _expand_all(page)
            parsed = parse_body_text(await page.inner_text("body"), page.url)
            if parsed:
                return parsed, await page.title(), page.url

            if EVENT_CARD_SELECTOR:
                locator = page.locator(EVENT_CARD_SELECTOR)
                texts = await locator.all_inner_texts()
            else:
                # Heuristique : repère les plus petits blocs DOM contenant plusieurs cotes.
                texts = await page.evaluate("""() => {
                  const re = /(?<![\\w])([1-9]\\d{0,2}[.,]\\d{1,3})(?![\\w])/g;
                  const nodes = [...document.querySelectorAll('article, li, section, div')];
                  const candidates = [];
                  for (const el of nodes) {
                    const r = el.getBoundingClientRect();
                    if (r.width < 120 || r.height < 25) continue;
                    const text = (el.innerText || '').trim();
                    if (text.length < 20 || text.length > 1800) continue;
                    const odds = text.match(re) || [];
                    if (odds.length < 2) continue;
                    const childHasOdds = [...el.children].some(ch => {
                      const t = ch.innerText || '';
                      return (t.match(re) || []).length >= 2 && t.length < text.length;
                    });
                    if (!childHasOdds) candidates.push(text);
                  }
                  return [...new Set(candidates)];
                }""")
            matches = []
            for text in texts:
                item = _parse_card(text, page.url)
                if item:
                    matches.append(item)

            # Déduplication par équipe et heure.
            unique = {}
            for match in matches:
                unique[(match["home"].lower(), match["away"].lower(), match["kickoff"])] = match
            return list(unique.values()), await page.title(), page.url
        finally:
            await browser.close()


DATE_LINE = re.compile(r"^(?:Aujourd.hui|Today)\s+(\d{1,2}:\d{2})$", re.I)
ODDS_ROW = re.compile(r"(?:\d+[.,]\d{2}){3}")
ONE_ODD = re.compile(r"\d+[.,]\d{2}")
PLUS_ROW = re.compile(r"\+\d+")


def _three_odds(row):
    vals = [float(x.replace(",", ".")) for x in ONE_ODD.findall(row)]
    return vals if len(vals) == 3 and all(1.01 <= v <= 1000 for v in vals) else None


def parse_body_text(text, source_url):
    """Lit les deux présentations de Winner.bet :
    A) compétition / date / équipe / v / équipe / 1 cote / X cote / 2 cote
    B) compétition / +N / équipe / équipe / 3 cotes collées / date"""
    lines = [re.sub(r"\s+", " ", x).strip() for x in text.splitlines()]
    lines = [x for x in lines if x]
    found = {}
    for d, line in enumerate(lines):
        m = DATE_LINE.match(line)
        if not m:
            continue
        comp = home = away = odds = None
        if d >= 4 and ODDS_ROW.fullmatch(lines[d - 1].replace(" ", "")):
            odds = _three_odds(lines[d - 1].replace(" ", ""))
            away, home = lines[d - 2], lines[d - 3]
            k = d - 4
            if PLUS_ROW.fullmatch(lines[k]):
                k -= 1
            comp = lines[k] if k >= 0 else ""
        elif (d >= 1 and d + 9 < len(lines) and lines[d + 2].lower() in ("v", "vs", "vs.")
              and lines[d + 4] == "1" and lines[d + 6].upper() == "X" and lines[d + 8] == "2"):
            odds = _three_odds(" ".join(lines[d + 5:d + 10:2]).replace(" ", ""))
            home, away, comp = lines[d + 1], lines[d + 3], lines[d - 1]
        if not odds or not home or not away or home == away or len(home) > 70 or len(away) > 70:
            continue
        kickoff = m.group(1)
        key = hashlib.sha1(f"{home}|{away}|{kickoff}|{comp}".encode()).hexdigest()[:16]
        found[key] = {
            "id": key, "home": home, "away": away, "competition": comp or "", "kickoff": kickoff,
            "source_url": source_url, "raw_excerpt": f"{comp}\n{home}\n{away}",
            "markets": [{"market": "1X2", "selection": home, "odds": str(odds[0])},
                        {"market": "1X2", "selection": "Match nul", "odds": str(odds[1])},
                        {"market": "1X2", "selection": away, "odds": str(odds[2])}],
        }
    return list(found.values())


async def _expand_all(page, max_clicks=25):
    """Clique sur « Afficher plus » jusqu'à ce que tous les matchs soient chargés."""
    pat = re.compile(r"^(Afficher plus|Voir plus|Show more|Load more)$", re.I)
    for _ in range(max_clicks):
        try:
            btn = page.get_by_text(pat).first
            await btn.scroll_into_view_if_needed(timeout=2000)
            await btn.click(timeout=2000)
            await page.wait_for_timeout(1200)
        except Exception:
            break


async def scrape_winner(attempts=3):
    """3 tentatives avec pause croissante ; délai maximal de 150 s par tentative."""
    last = None
    for i in range(attempts):
        try:
            result = await asyncio.wait_for(_scrape_once(), timeout=150)
            if result[0] or i == attempts - 1:
                return result
            last = None
        except Exception as exc:
            last = exc
        await asyncio.sleep(5 * (i + 1))
    if last:
        raise last
    return [], "", ""
