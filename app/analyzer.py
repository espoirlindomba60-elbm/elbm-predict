from collections import defaultdict

def analyze_match(match):
    """Classe les cotes observées. Ce calcul ne remplace pas un modèle sportif indépendant."""
    markets = match.get("markets", [])
    groups = defaultdict(list)
    for item in markets:
        try:
            odd = float(str(item.get("odds", "")).replace(",", "."))
        except (TypeError, ValueError):
            continue
        if odd <= 1.0 or odd > 1000:
            continue
        market_name = (item.get("market") or "Marché non identifié").strip()
        groups[market_name].append({**item, "odds": odd})

    candidates = []
    for market_name, outcomes in groups.items():
        if len(outcomes) < 2:
            # Une cote isolée ne permet pas de retirer la marge du bookmaker.
            for outcome in outcomes:
                candidates.append({
                    **outcome, "market": market_name,
                    "market_probability": round(100 / outcome["odds"], 1),
                    "probability_type": "implicite brute",
                    "note": "Marché incomplet : probabilité non normalisée."
                })
            continue

        raw = [1 / x["odds"] for x in outcomes]
        total = sum(raw)
        for outcome, p in zip(outcomes, raw):
            normalized = (p / total) * 100
            candidates.append({
                **outcome, "market": market_name,
                "market_probability": round(normalized, 1),
                "probability_type": "implicite normalisée",
                "note": "Probabilité déduite des cotes du marché, marge estimée retirée."
            })

    if not candidates:
        return None

    # Choix provisoire : issue la plus probable selon les cotes du marché.
    # Ce n'est pas une estimation indépendante de la probabilité réelle.
    best = max(candidates, key=lambda x: x["market_probability"])
    return {
        "market": best["market"],
        "selection": best.get("selection", "Issue"),
        "odds": best["odds"],
        "probability": best["market_probability"],
        "probability_type": best["probability_type"],
        "note": best["note"],
        "method": "Classement des probabilités implicites des cotes Winner.bet"
    }

def analyze_matches(matches):
    for match in matches:
        match["best_pick"] = analyze_match(match)
    return matches
          
