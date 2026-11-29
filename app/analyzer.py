import re
from collections import defaultdict
from math import prod

MIN_USEFUL_ODD = 1.20
METHOD = "Probabilités normalisées + cohérence entre marchés + mouvement des cotes"
DC_ROLES = {"1X": ("1", "X"), "X2": ("X", "2"), "12": ("1", "2")}


def _clean(s):
    return re.sub(r"[^a-z0-9 ]", "", (s or "").lower()).strip()


def _kind(market):
    m = market.lower()
    if any(k in m for k in ("half", "mi-temps", "mi temps", "corner", "handicap")):
        return "other"
    if "double chance" in m:
        return "dc"
    if "both teams" in m or "gg/ng" in m or "deux" in m:
        return "btts"
    if "over/under" in m or "plus/moins" in m or "total goals" in m:
        return "ou"
    if any(k in m for k in ("1x2", "match result", "full time", "cotes principales")):
        return "1x2"
    return "other"


def _role(sel, home, away):
    s, h, a = _clean(sel), _clean(home), _clean(away)
    if s in ("x", "draw", "nul", "match nul") or "draw" in s or re.search(r"\bnul\b", s):
        return "X"
    if s in ("1", "home") or (h and h in s):
        return "1"
    if s in ("2", "away") or (a and a in s):
        return "2"
    return None


def _dc_role(sel, home, away):
    s, h, a = _clean(sel), _clean(home), _clean(away)
    c = s.replace(" ", "")
    if c in ("1x", "x1"):
        return "1X"
    if c in ("x2", "2x"):
        return "X2"
    if c == "12":
        return "12"
    nul = "draw" in s or re.search(r"\bnul\b", s)
    if h and h in s and nul:
        return "1X"
    if a and a in s and nul:
        return "X2"
    if h and a and h in s and a in s:
        return "12"
    return None


def _fair_1x2(groups, home, away):
    """Probabilités 1/X/2 sans marge du bookmaker, si le marché 1X2 est complet."""
    for name, outs in groups.items():
        if _kind(name) != "1x2" or len(outs) != 3:
            continue
        roles = {_role(o["selection"], home, away): o for o in outs}
        if set(roles) != {"1", "X", "2"}:
            continue
        inv = {r: 1 / o["odds"] for r, o in roles.items()}
        total = sum(inv.values())
        return {r: v / total for r, v in inv.items()}, total - 1
    return None, None


def _dc_fair(groups, home, away):
    """Probabilités des 3 doubles chances (somme = 2) sans marge, si le marché est complet."""
    for name, outs in groups.items():
        if _kind(name) != "dc" or len(outs) != 3:
            continue
        roles = {_dc_role(o["selection"], home, away): o for o in outs}
        if set(roles) != set(DC_ROLES):
            continue
        inv = {r: 1 / o["odds"] for r, o in roles.items()}
        k = sum(inv.values()) / 2
        return {r: v / k for r, v in inv.items()}
    return None


def _consensus(fair, dc):
    """Fusionne les probabilités du 1X2 avec celles déduites du Double chance.
    Retourne (probabilités, écart maximal entre les deux sources ou None)."""
    if not dc:
        return fair, None
    d = {"1": (dc["1X"] + dc["12"] - dc["X2"]) / 2, "X": (dc["1X"] + dc["X2"] - dc["12"]) / 2,
         "2": (dc["12"] + dc["X2"] - dc["1X"]) / 2}
    if min(d.values()) <= 0:
        return fair, None
    if not fair:
        return d, None
    return {r: (fair[r] + d[r]) / 2 for r in d}, max(abs(fair[r] - d[r]) for r in d)


def _risk(prob):
    return "Faible" if prob >= 65 else "Modéré" if prob >= 45 else "Élevé"


def analyze_match(match, prev=None):
    """Analyse tous les marchés fournis (1X2, Double chance, Plus/Moins, les deux équipes
    marquent, mi-temps…) et ne retourne qu'UN pronostic : celui qui a le plus de chances de se réaliser."""
    prev = prev or {}
    home, away = match.get("home", ""), match.get("away", "")
    groups, seen = defaultdict(list), set()
    for it in match.get("markets", []):
        try:
            odd = float(str(it.get("odds", "")).replace(",", "."))
        except ValueError:
            continue
        if not 1.01 <= odd <= 1000:
            continue
        name = (it.get("market") or "Marché non identifié").strip()
        sel = (it.get("selection") or "Issue").strip()
        if (name, sel) not in seen:
            seen.add((name, sel))
            groups[name].append({"selection": sel, "odds": odd})

    fair, fair_margin = _fair_1x2(groups, home, away)
    est, gap = _consensus(fair, _dc_fair(groups, home, away))
    n_markets = sum(1 for o in groups.values() if len(o) >= 2)
    n_odds = sum(len(o) for o in groups.values())
    adj = 0 if gap is None else 4 if gap <= 0.04 else -6 if gap > 0.10 else 0

    cands = []
    for name, outs in groups.items():
        kind = _kind(name)
        inv = [1 / o["odds"] for o in outs]
        total = sum(inv)
        complete = len(outs) >= 2 and not (kind == "dc" and len(outs) != 3)
        denom = total / 2 if kind == "dc" else total
        margin = (denom - 1) if complete else None
        for o, p in zip(outs, inv):
            prob = (p / denom if complete else p) * 100
            edge = None
            if est and kind == "dc":
                role = _dc_role(o["selection"], home, away)
                if role:
                    fp = sum(est[r] for r in DC_ROLES[role])
                    prob, edge = fp * 100, o["odds"] * fp - 1
            elif est and kind == "1x2":
                role = _role(o["selection"], home, away)
                if role:
                    prob = est[role] * 100
            conf = prob + (adj if kind in ("1x2", "dc") else 0)
            if not complete:
                conf -= 12
            if margin is not None and margin > 0.08:
                conf -= (margin - 0.08) * 100
            if edge is not None and edge > 0.02:
                conf += 4
            old = prev.get(f"{name}|{o['selection']}")
            trend = None
            if old:
                ch = (o["odds"] - old) / old
                trend = "baisse" if ch <= -0.03 else "hausse" if ch >= 0.03 else "stable"
                conf += 3 if trend == "baisse" else -3 if trend == "hausse" else 0
            cands.append({
                "market": name, "selection": o["selection"], "odds": o["odds"],
                "probability": round(prob, 1), "confidence": round(max(5, min(95, conf))),
                "risk": _risk(prob), "trend": trend,
                "edge": round(edge, 3) if edge is not None else None, "complete": complete,
            })
    if est and not any(_kind(n) == "dc" for n in groups) and max(est.values()) < 0.55:
        # Match ouvert et pas de Double chance fourni : on le déduit du 1X2 (cotes estimées, marge incluse)
        k = 1 + (fair_margin or 0)
        names = {"1X": f"{home} ou Match nul", "X2": f"Match nul ou {away}", "12": f"{home} ou {away}"}
        for label, roles in DC_ROLES.items():
            fp = sum(est[r] for r in roles)
            e_odd = 1 / (fp * k)
            if e_odd >= 1.10:
                conf = fp * 100 - max(0, (fair_margin or 0) - 0.08) * 100
                cands.append({"market": "Double chance (cote estimée)", "selection": names[label],
                              "odds": round(e_odd, 2), "probability": round(fp * 100, 1),
                              "confidence": round(max(5, min(95, conf))), "risk": _risk(fp * 100),
                              "trend": None, "edge": None, "complete": True, "estimated": True})
    if not cands:
        return None

    # Un seul pronostic : la sélection la plus probable. Si sa cote est dérisoire (< 1.20),
    # on lui préfère une sélection à cote utile presque aussi probable (écart de confiance <= 12).
    safe = max(cands, key=lambda c: c["confidence"])
    if safe["odds"] < MIN_USEFUL_ODD:
        close = [c for c in cands if c["odds"] >= MIN_USEFUL_ODD and c["confidence"] >= safe["confidence"] - 12]
        if close:
            safe = max(close, key=lambda c: c["confidence"])

    insights = []
    probs = None
    if est:
        probs = {"home": round(est["1"] * 100, 1), "draw": round(est["X"] * 100, 1),
                 "away": round(est["2"] * 100, 1)}
        top = max(est, key=est.get)
        if est[top] >= 0.65:
            insights.append(f"Net favori : {home if top == '1' else away if top == '2' else 'le nul'}.")
        elif est[top] < 0.42:
            insights.append("Match très ouvert : aucune issue ne domine, prudence.")
        if est["X"] >= 0.30:
            insights.append(f"Risque de match nul élevé ({probs['draw']} %).")
    if fair_margin is not None and fair_margin > 0.10:
        insights.append(f"Marge du bookmaker élevée ({fair_margin * 100:.0f} %) : cotes moins fiables.")
    if gap is not None:
        insights.append("Les cotes 1X2 et Double chance concordent : estimation plus fiable." if gap <= 0.04
                        else "Les cotes 1X2 et Double chance se contredisent : vérifie-les." if gap > 0.10 else
                        "Les cotes 1X2 et Double chance sont proches.")
    if safe["trend"] == "baisse":
        insights.append("La cote de cette sélection baisse : le marché la soutient de plus en plus.")
    elif safe["trend"] == "hausse":
        insights.append("La cote de cette sélection monte : le marché perd confiance.")
    if any(c["edge"] and c["edge"] > 0.02 for c in cands):
        insights.append("Une cote Double chance est supérieure à sa valeur déduite du 1X2.")
    if safe.get("estimated"):
        insights.append("Cote Double chance estimée à partir du 1X2 : vérifie la cote réelle sur Winner.bet.")
    if safe["odds"] < MIN_USEFUL_ODD:
        insights.append("Cote très basse : issue probable mais gain minime.")
    if not safe["complete"]:
        insights.append("Marché incomplet : probabilité non normalisée, fiabilité réduite.")

    return {
        **safe,
        "probability_type": "implicite normalisée" if safe["complete"] else "implicite brute",
        "note": "Probabilité déduite des cotes du marché, marge du bookmaker retirée.",
        "method": METHOD, "probs": probs, "insights": insights, "alternatives": [],
        "markets_used": n_markets, "odds_used": n_odds,
    }


def analyze_matches(matches, prev_map=None):
    prev_map = prev_map or {}
    for m in matches:
        m["best_pick"] = analyze_match(m, prev_map.get(m["id"]))
    return matches


def build_combo(matches, size=3, min_conf=60):
    """Combiné des sélections les plus fiables (matchs différents, cote >= 1.25)."""
    pool = [(m, m["best_pick"]) for m in matches
            if m.get("best_pick") and not m["best_pick"].get("estimated") and m["best_pick"]["odds"] >= 1.25
            and m["best_pick"]["confidence"] >= min_conf]
    pool.sort(key=lambda x: x[1]["confidence"], reverse=True)
    legs = pool[:size]
    if len(legs) < 2:
        return None
    return {
        "legs": [{"match": f"{m['home']} - {m['away']}", "selection": p["selection"],
                  "market": p["market"], "odds": p["odds"], "confidence": p["confidence"]}
                 for m, p in legs],
        "total_odds": round(prod(p["odds"] for _, p in legs), 2),
        "probability": round(prod(p["probability"] / 100 for _, p in legs) * 100, 1),
        "warning": "Un combiné multiplie les risques : une seule erreur perd tout.",
    }
