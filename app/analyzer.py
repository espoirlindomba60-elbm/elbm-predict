import re
from collections import defaultdict
from math import prod

MIN_USEFUL_ODD = 1.20
METHOD = "Cotes normalisées + forme des 10 derniers matchs + évolution des cotes"
DC_ROLES = {"1X": ("1", "X"), "X2": ("X", "2"), "12": ("1", "2")}


def _clean(s):
    return re.sub(r"[^a-z0-9 ]", "", (s or "").lower()).strip()


def _kind(market):
    m = market.lower()
    if any(k in m for k in ("corner", "handicap")):
        return "other"
    if any(k in m for k in ("half", "mi-temps", "1st half", "first half")):
        return "half"
    if "double chance" in m:
        return "dc"
    if "both teams" in m or "gg/ng" in m or "les deux equipes" in m or "les deux équipes" in m:
        return "btts"
    if "over/under" in m or "total goals" in m or "plus/moins" in m or "total de buts" in m:
        return "ou"
    if any(k in m for k in ("1x2", "match result", "full time", "cotes principales")):
        return "1x2"
    return "other"


def _role(sel, home, away):
    s, h, a = _clean(sel), _clean(home), _clean(away)
    if s in ("x", "draw", "nul", "match nul") or "draw" in s:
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
    if h and h in s and "draw" in s:
        return "1X"
    if a and a in s and "draw" in s:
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


def _risk(prob):
    return "Faible" if prob >= 65 else "Modéré" if prob >= 45 else "Élevé"


def _selection_form_probability(kind, selection, home, away, home_name="", away_name=""):
    """Estimation empirique simple issue des 10 derniers matchs des deux clubs."""
    if not home or not away:
        return None
    s = _clean(selection)
    def avg(a, b):
        vals = [v for v in (a, b) if isinstance(v, (int, float))]
        return sum(vals) / len(vals) if vals else None
    if kind == "btts":
        yes = avg(home.get("btts_rate"), away.get("btts_rate"))
        if yes is None: return None
        return 100 - yes if any(x in s for x in ("no", "non")) else yes
    if kind == "ou":
        over = avg(home.get("over25_rate"), away.get("over25_rate"))
        if over is None: return None
        under = any(x in s for x in ("under", "moins", "-2", "moins de"))
        return 100 - over if under else over
    if kind in ("1x2", "half"):
        prefix = "ht_" if kind == "half" else ""
        hwin = home.get("win_rate" if not prefix else "ht_win_rate")
        hloss = home.get("loss_rate" if not prefix else "ht_loss_rate")
        awin = away.get("win_rate" if not prefix else "ht_win_rate")
        aloss = away.get("loss_rate" if not prefix else "ht_loss_rate")
        draw = avg(home.get("draw_rate" if not prefix else "ht_draw_rate"), away.get("draw_rate" if not prefix else "ht_draw_rate"))
        role = _role(selection, home_name, away_name)
        if role == "1": return avg(hwin, aloss)
        if role == "2": return avg(awin, hloss)
        if role == "X": return draw
    if kind == "dc":
        role = _dc_role(selection, home_name, away_name)
        if role == "1X": return 100 - avg(away.get("win_rate"), home.get("loss_rate"))
        if role == "X2": return 100 - avg(home.get("win_rate"), away.get("loss_rate"))
        if role == "12": return 100 - avg(home.get("draw_rate"), away.get("draw_rate"))
    return None


def _apply_form(candidate, form, home_name="", away_name=""):
    if not form or not form.get("home") or not form.get("away"):
        return candidate
    empirical = _selection_form_probability(candidate["kind"], candidate["selection"], form["home"], form["away"], home_name, away_name)
    if empirical is None:
        return candidate
    # Pondération prudente : 70 % marché, 30 % fréquence historique.
    market_probability = candidate["probability"]
    blended = market_probability * 0.70 + empirical * 0.30
    candidate["market_probability"] = round(market_probability, 1)
    candidate["form_probability"] = round(empirical, 1)
    candidate["probability"] = round(blended, 1)
    candidate["confidence"] = round(max(5, min(95, blended)))
    candidate["risk"] = _risk(blended)
    candidate["form_used"] = True
    return candidate


def analyze_match(match, prev=None):
    """Retourne un pronostic principal, des alternatives et des observations."""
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
    recent_form = match.get("recent_form")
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
            if kind == "dc" and fair:
                role = _dc_role(o["selection"], home, away)
                if role:
                    fp = sum(fair[r] for r in DC_ROLES[role])
                    prob, edge = fp * 100, o["odds"] * fp - 1
            conf = prob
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
            candidate = {
                "market": name, "selection": o["selection"], "odds": o["odds"],
                "kind": kind,
                "probability": round(prob, 1), "confidence": round(max(5, min(95, conf))),
                "risk": _risk(prob), "trend": trend,
                "edge": round(edge, 3) if edge is not None else None, "complete": complete,
            }
            cands.append(_apply_form(candidate, recent_form, home, away))
    if fair and not any(_kind(n) == "dc" for n in groups) and max(fair.values()) < 0.55:
        # Match ouvert : on ajoute les doubles chances déduites du 1X2 (cotes estimées, marge incluse)
        k = 1 + fair_margin
        names = {"1X": f"{home} ou Match nul", "X2": f"Match nul ou {away}", "12": f"{home} ou {away}"}
        for label, roles in DC_ROLES.items():
            fp = sum(fair[r] for r in roles)
            est = 1 / (fp * k)
            if est >= 1.10:
                conf = fp * 100 - max(0, fair_margin - 0.08) * 100
                cands.append({"market": "Double chance (cote estimée)", "selection": names[label],
                              "odds": round(est, 2), "probability": round(fp * 100, 1),
                              "confidence": round(max(5, min(95, conf))), "risk": _risk(fp * 100),
                              "trend": None, "edge": None, "complete": True, "estimated": True, "kind": "dc"})
    if not cands:
        return None

    # Un seul pronostic principal : priorité à la probabilité ajustée, puis à la confiance.
    safe = max(cands, key=lambda c: (c["probability"], c["confidence"], c["odds"]))

    insights = []
    probs = None
    if fair:
        probs = {"home": round(fair["1"] * 100, 1), "draw": round(fair["X"] * 100, 1),
                 "away": round(fair["2"] * 100, 1)}
        top = max(fair, key=fair.get)
        if fair[top] >= 0.65:
            insights.append(f"Net favori : {home if top == '1' else away if top == '2' else 'le nul'}.")
        elif fair[top] < 0.42:
            insights.append("Match très ouvert : aucune issue ne domine, prudence.")
        if fair["X"] >= 0.30:
            insights.append(f"Risque de match nul élevé ({probs['draw']} %).")
        if fair_margin > 0.10:
            insights.append(f"Marge du bookmaker élevée ({fair_margin * 100:.0f} %) : cotes moins fiables.")
    if safe.get("form_used"):
        insights.append(f"Forme récente intégrée : cote {safe['market_probability']} %, historique {safe['form_probability']} % (pondération 70/30).")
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

    safe.pop("kind", None)
    return {
        **safe,
        "probability_type": "implicite normalisée" if safe["complete"] else "implicite brute",
        "note": "Probabilité déduite des cotes du marché, marge du bookmaker retirée.",
        "method": METHOD, "probs": probs, "insights": insights,
        "recent_form": recent_form, "form_status": match.get("form_status", "Non renseigné"),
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
