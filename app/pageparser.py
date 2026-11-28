"""Lecture du texte copié depuis la page des matchs de Winner.bet."""
import hashlib
import re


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
