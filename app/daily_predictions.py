"""Moteur de marchés pré-match ELBM PREDICT.

Les marchés sont calculés à partir des scores et des données historiques PitchAPI.
Les marchés exigeant une donnée absente sont explicitement marqués indisponibles.
"""
from math import exp, factorial


def _poisson(lam, max_goals=10):
    lam = max(0.01, min(float(lam), 5.0))
    vals = [exp(-lam) * lam**k / factorial(k) for k in range(max_goals + 1)]
    z = sum(vals) or 1
    return [v / z for v in vals]


def _matrix(h_lam, a_lam):
    hp, ap = _poisson(h_lam), _poisson(a_lam)
    return {(h, a): hp[h] * ap[a] for h in range(len(hp)) for a in range(len(ap))}


def _prob(matrix, pred):
    return sum(p for (h, a), p in matrix.items() if pred(h, a))


def _pick(market, selection, probability, reason=None, **extra):
    if probability is None:
        return None
    return {"market": market, "selection": selection,
            "probability": round(max(0, min(1, probability)) * 100, 1),
            "reason": reason or "Estimation statistique PitchAPI", **extra}


def _best(items):
    items = [x for x in items if x]
    return max(items, key=lambda x: x['probability']) if items else None


def _group(number, title, picks=None, note="", available=None):
    picks = [p for p in (picks or []) if p]
    if available is None:
        available = bool(picks)
    return {"number": number, "title": title,
            "status": "available" if available and picks else "unavailable",
            "picks": picks, "note": note if picks else (note or "Données PitchAPI insuffisantes pour ce marché.")}


def _mean(form, key):
    value = form.get(key)
    return float(value) if isinstance(value, (int, float)) else None


def _line_pick(market, line, over_probability):
    if over_probability is None:
        return None
    under = 1 - over_probability
    return _pick(market, f"{'Over' if over_probability >= under else 'Under'} {line}", max(over_probability, under))


def _result_probs(matrix):
    return (_prob(matrix, lambda h,a: h>a), _prob(matrix, lambda h,a: h==a), _prob(matrix, lambda h,a: h<a))


def _side_period_matrix(home_form, away_form, overall_h, overall_a, period):
    h = _mean(home_form, f'{period}_scored'); hc = _mean(home_form, f'{period}_conceded')
    a = _mean(away_form, f'{period}_scored'); ac = _mean(away_form, f'{period}_conceded')
    n = min(int(home_form.get('halftime_n', 0)), int(away_form.get('halftime_n', 0)))
    if h is not None and hc is not None and a is not None and ac is not None and n >= 3:
        return _matrix((0.55*h + 0.45*ac), (0.55*a + 0.45*hc)), 'données événementielles par période', n
    # Split de secours, explicitement identifié comme estimation du modèle et non comme stats observées.
    ratio = 0.44 if period == 'first_half' else 0.56
    return _matrix(overall_h*ratio, overall_a*ratio), 'répartition estimée du modèle global (pas de données de mi-temps suffisantes)', 0


def _extract_stat_candidates(form, key, label, thresholds):
    avg = _mean(form, key)
    n = int(form.get('corners_n' if 'corner' in key else 'cards_n', 0))
    if avg is None or n < 3:
        return []
    dist = _poisson(avg, 18)
    out=[]
    for line in thresholds:
        over=sum(dist[int(line)+1:]) if float(line).is_integer() else sum(dist[int(line)+1:])
        out.append(_line_pick(label, line, over))
    return out


def analyze_daily_fixture(fixture, home_form, away_form, market_data=None):
    market_data = market_data or {}
    home, away = fixture['home'], fixture['away']
    hn, an = int(home_form.get('n',0)), int(away_form.get('n',0))
    if min(hn, an) < 3:
        note = 'Moins de 3 matchs terminés disponibles pour une équipe : les probabilités ne sont pas générées.'
        groups = [_group(i,t,[],note,False) for i,t in [
            (1,'Résultat du match'),(2,'Nombre total de buts (Over / Under)'),(3,'Les deux équipes marquent (BTTS)'),
            (4,'Première mi-temps'),(5,'Deuxième mi-temps'),(6,'Score exact'),(7,'Handicaps'),
            (8,'Résultats combinés'),(9,'Corners'),(10,'Cartons'),(11,'Buteurs'),(12,'Autres marchés')]]
        return {'id':fixture['id'],'home':home,'away':away,'competition':fixture.get('league','Football'),
                'kickoff':fixture.get('kickoff',''),'kickoff_utc':fixture.get('kickoff_utc'),
                'status':fixture.get('status','unknown'),'home_form':home_form,'away_form':away_form,
                'expected_goals':None,'quality':'insuffisante','groups':groups,'best_pick':None,
                'source':'PitchAPI','method':'Échantillon insuffisant','warning':note}

    # Modèle buts : forme générale pondérée par attaque et défense adverse.
    reliability=min(1.0,min(hn,an)/8)
    h_lam=(0.52*float(home_form.get('scored',1.2))+0.48*float(away_form.get('conceded',1.2)))*(1+0.08*reliability)
    a_lam=(0.52*float(away_form.get('scored',1.2))+0.48*float(home_form.get('conceded',1.2)))*(1-0.025*reliability)
    matrix=_matrix(h_lam,a_lam)
    ph,px,pa=_result_probs(matrix)
    p1x,px2,p12=ph+px,px+pa,ph+pa
    p_btts=_prob(matrix,lambda h,a:h>0 and a>0)
    total_p=lambda line:_prob(matrix,lambda h,a:h+a>line)
    reason=f"Poisson · λ {home}={h_lam:.2f}, λ {away}={a_lam:.2f} · forme {hn}/{an} matchs."

    # 1. Résultat 1X2, doubles chances, aucun but, premier/dernier buteur équipe.
    g1=[_pick('Résultat 1X2',f'1 · {home}',ph),_pick('Résultat 1X2','X · Nul',px),_pick('Résultat 1X2',f'2 · {away}',pa),
        _pick('Double chance',f'1X · {home} ou nul',p1x),_pick('Double chance','12 · pas de nul',p12),_pick('Double chance',f'X2 · nul ou {away}',px2),
        _pick('Aucun but','0-0',_prob(matrix,lambda h,a:h==0 and a==0))]
    # first/last scoring team derived from observed team event rates, only when both sides have event samples
    if min(int(home_form.get('events_n',0)),int(away_form.get('events_n',0)))>=3:
        hf=_mean(home_form,'first_goal_rate') or 0; af=_mean(away_form,'first_goal_rate') or 0
        hl=_mean(home_form,'last_goal_rate') or 0; al=_mean(away_form,'last_goal_rate') or 0
        if hf+af>0:
            g1 += [_pick('Premier à marquer',home,hf/(hf+af)),_pick('Premier à marquer',away,af/(hf+af))]
        if hl+al>0:
            g1 += [_pick('Dernier à marquer',home,hl/(hl+al)),_pick('Dernier à marquer',away,al/(hl+al))]
    group1=[]
    for market_name in ('Résultat 1X2','Double chance','Aucun but','Premier à marquer','Dernier à marquer'):
        choice=_best([p for p in g1 if p['market']==market_name])
        if choice: group1.append(choice)

    # 2. O/U full match.
    g2=[_line_pick('Total buts',line,total_p(line)) for line in (0.5,1.5,2.5,3.5,4.5)]

    # 3. BTTS full and each half combination if split models exist/fallback.
    h1_matrix,h1_method,h1_n=_side_period_matrix(home_form,away_form,h_lam,a_lam,'first_half')
    h2_matrix,h2_method,h2_n=_side_period_matrix(home_form,away_form,h_lam,a_lam,'second_half')
    btts_h1=_prob(h1_matrix,lambda h,a:h>0 and a>0)
    btts_h2=_prob(h2_matrix,lambda h,a:h>0 and a>0)
    g3=[_pick('BTTS match','GG / Oui',p_btts),_pick('BTTS match','NG / Non',1-p_btts),
        _pick('BTTS mi-temps','GG/GG · les deux marquent dans les deux mi-temps',btts_h1*btts_h2),
        _pick('BTTS mi-temps','GG/NG · les deux marquent seulement en 1re mi-temps',btts_h1*(1-btts_h2)),
        _pick('BTTS mi-temps','NG/GG · les deux marquent seulement en 2e mi-temps',(1-btts_h1)*btts_h2),
        _pick('BTTS mi-temps','NG/NG · aucune mi-temps avec les deux équipes', (1-btts_h1)*(1-btts_h2))]

    # 4. First half.
    h1_1,h1_x,h1_2=_result_probs(h1_matrix)
    g4=[_pick('1X2 première mi-temps',f'1 · {home}',h1_1),_pick('1X2 première mi-temps','X',h1_x),_pick('1X2 première mi-temps',f'2 · {away}',h1_2),
        _pick('Double chance 1re mi-temps','1X',h1_1+h1_x),_pick('Double chance 1re mi-temps','12',h1_1+h1_2),_pick('Double chance 1re mi-temps','X2',h1_x+h1_2)]
    for line in (0.5,1.5):
        g4.append(_line_pick('Buts 1re mi-temps',line,_prob(h1_matrix,lambda h,a,l=line:h+a>l)))
    g4 += [_pick('BTTS 1re mi-temps','Oui',btts_h1),_pick('BTTS 1re mi-temps','Non',1-btts_h1)]

    # 5. Second half.
    h2_1,h2_x,h2_2=_result_probs(h2_matrix)
    g5=[_pick('1X2 deuxième mi-temps',f'1 · {home}',h2_1),_pick('1X2 deuxième mi-temps','X',h2_x),_pick('1X2 deuxième mi-temps',f'2 · {away}',h2_2),
        _pick('Double chance 2e mi-temps','1X',h2_1+h2_x),_pick('Double chance 2e mi-temps','12',h2_1+h2_2),_pick('Double chance 2e mi-temps','X2',h2_x+h2_2),
        _pick('BTTS 2e mi-temps','Oui',btts_h2),_pick('BTTS 2e mi-temps','Non',1-btts_h2),
        _pick('Équipe qui marque en 2e mi-temps',home,_prob(h2_matrix,lambda h,a:h>0)),
        _pick('Équipe qui marque en 2e mi-temps',away,_prob(h2_matrix,lambda h,a:a>0))]
    for line in (0.5,1.5,2.5):
        g5.append(_line_pick('Buts 2e mi-temps',line,_prob(h2_matrix,lambda h,a,l=line:h+a>l)))

    # 6. Exact scores incl. other.
    score_list=[(0,0),(1,0),(0,1),(1,1),(2,0),(0,2),(2,1),(1,2),(2,2),(3,0),(0,3),(3,1),(1,3),(3,2),(2,3)]
    g6=[_pick('Score exact',f'{h}-{a}',matrix.get((h,a),0)) for h,a in score_list]
    other=1-sum(matrix.get(k,0) for k in score_list)
    g6.append(_pick('Score exact','Autre score',max(0,other)))

    # 7. European and Asian handicap; pushes noted for whole lines.
    g7=[]
    for line in (-2,-1,1,2):
        p1=_prob(matrix,lambda h,a,l=line:h-a+l>0); pxh=_prob(matrix,lambda h,a,l=line:h-a+l==0); p2=1-p1-pxh
        g7 += [_pick(f'Handicap européen {line:+d}',f'{home} {line:+d}',p1),_pick(f'Handicap européen {line:+d}','Nul handicap',pxh),_pick(f'Handicap européen {line:+d}',f'{away} {-line:+d}',p2)]
    for line in (-2.5,-1.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5,-.5