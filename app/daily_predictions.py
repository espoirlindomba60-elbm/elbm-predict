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
    for line in (-2.5,-1.5,-0.5,0.5,1.5,2.5):
        g7 += [_pick('Handicap asiatique',f'{home} {line:+g}',_prob(matrix,lambda h,a,l=line:h-a+l>0)),
               _pick('Handicap asiatique',f'{away} {-line:+g}',_prob(matrix,lambda h,a,l=line:a-h-l>0))]

    # 8. Joint outcomes: exact matrix for full-time markets; independent halves for HT/FT.
    g8=[]
    for label,pred in [('1',lambda h,a:h>a),('X',lambda h,a:h==a),('2',lambda h,a:h<a)]:
        for line in (1.5,2.5,3.5):
            for side,totpred in [('Over',lambda h,a,l=line:h+a>l),('Under',lambda h,a,l=line:h+a<l)]:
                g8.append(_pick('1X2 + Over/Under',f'{label} + {side} {line}',_prob(matrix,lambda h,a,p=pred,t=totpred:p(h,a) and t(h,a))))
        g8.append(_pick('1X2 + BTTS',f'{label} + BTTS Oui',_prob(matrix,lambda h,a,p=pred:p(h,a) and h>0 and a>0)))
    for label,pred in [('1X',lambda h,a:h>=a),('X2',lambda h,a:a>=h),('12',lambda h,a:h!=a)]:
        for line in (1.5,2.5,3.5):
            for side,tpred in [('Over',lambda h,a,l=line:h+a>l),('Under',lambda h,a,l=line:h+a<l)]:
                g8.append(_pick('Double chance + Over/Under',f'{label} + {side} {line}',_prob(matrix,lambda h,a,p=pred,t=tpred:p(h,a) and t(h,a))))
        g8.append(_pick('Double chance + BTTS',f'{label} + Oui',_prob(matrix,lambda h,a,p=pred:p(h,a) and h>0 and a>0)))
    for h1res,h1pred in [('1',lambda h,a:h>a),('X',lambda h,a:h==a),('2',lambda h,a:h<a)]:
        for line in (0.5,1.5):
            for side,tpred in [('Over',lambda h,a,l=line:h+a>l),('Under',lambda h,a,l=line:h+a<l)]:
                g8.append(_pick('Résultat mi-temps + Over/Under',f'{h1res} + {side} {line}',_prob(h1_matrix,lambda h,a,p=h1pred,t=tpred:p(h,a) and t(h,a))))
        for ftres,ftpred in [('1',lambda h,a:h>a),('X',lambda h,a:h==a),('2',lambda h,a:h<a)]:
            prob=sum(p1*p2 for (a1,b1),p1 in h1_matrix.items() for (a2,b2),p2 in h2_matrix.items() if h1pred(a1,b1) and ftpred(a1+a2,b1+b2))
            g8.append(_pick('Mi-temps / Fin du match',f'{h1res}/{ftres}',prob))
    # HT result + FT result is covered above. FT + exact score joint is exactly the exact score itself.
    g8 += [_pick('Résultat final + score exact',f'{h}-{a}',p) for (h,a),p in sorted(matrix.items(),key=lambda x:x[1],reverse=True)[:5]]

    # 9. Corners: use observed corner averages, not goals-based proxies.
    c_h=_mean(home_form,'corners_for'); c_ha=_mean(home_form,'corners_against')
    c_a=_mean(away_form,'corners_for'); c_aa=_mean(away_form,'corners_against')
    cn=min(int(home_form.get('corners_n',0)),int(away_form.get('corners_n',0)))
    g9=[]
    if cn>=3 and all(v is not None for v in (c_h,c_ha,c_a,c_aa)):
        ch=max(0.1,(c_h+c_aa)/2); ca=max(0.1,(c_a+c_ha)/2); ct=ch+ca
        for line in (7.5,8.5,9.5,10.5,11.5,12.5):
            dist=_poisson(ct,24); over=sum(dist[int(line)+1:]); g9.append(_line_pick('Total corners',line,over))
        for team,lam in ((home,ch),(away,ca)):
            d=_poisson(lam,18)
            for line in (2.5,3.5,4.5,5.5,6.5):
                g9.append(_line_pick(f'Corners {team}',line,sum(d[int(line)+1:])))
        g9 += [_pick('Équipe avec le plus de corners',home,_prob(_matrix(ch,ca),lambda h,a:h>a)),_pick('Équipe avec le plus de corners',away,_prob(_matrix(ch,ca),lambda h,a:a>h))]
        for period, own_h, opp_h, own_a, opp_a in (
            ('1re mi-temps',_mean(home_form,'corners_first_for'),_mean(home_form,'corners_first_against'),_mean(away_form,'corners_first_for'),_mean(away_form,'corners_first_against')),
            ('2e mi-temps',_mean(home_form,'corners_second_for'),_mean(home_form,'corners_second_against'),_mean(away_form,'corners_second_for'),_mean(away_form,'corners_second_against'))):
            if all(v is not None for v in (own_h,opp_h,own_a,opp_a)):
                lam_h=max(.1,(own_h+opp_a)/2); lam_a=max(.1,(own_a+opp_h)/2); d=_poisson(lam_h+lam_a,18)
                for line in (2.5,3.5,4.5,5.5):
                    g9.append(_line_pick(f'Corners {period}',line,sum(d[int(line)+1:])))
        for line in (-2.5,-1.5,1.5,2.5):
            g9 += [_pick('Handicap corners',f'{home} {line:+g}',_prob(_matrix(ch,ca),lambda h,a,l=line:h-a+l>0)),_pick('Handicap corners',f'{away} {-line:+g}',_prob(_matrix(ch,ca),lambda h,a,l=line:a-h-l>0))]
        g9_note=f'Moyennes issues de {cn} matchs avec statistiques de corners. Les premiers/derniers corners restent indisponibles sans chronologie dédiée des corners.'
    else:
        g9_note='Statistiques de corners non disponibles en quantité suffisante dans les derniers matchs.'

    # 10. Cards: event-derived yellow/red card counts.
    yn=min(int(home_form.get('cards_n',0)),int(away_form.get('cards_n',0)))
    g10=[]
    if yn>=3:
        yh=_mean(home_form,'yellow_for') or 0; ya=_mean(away_form,'yellow_for') or 0
        yha=_mean(home_form,'yellow_against') or 0; yaa=_mean(away_form,'yellow_against') or 0
        rh=_mean(home_form,'red_for') or 0; ra=_mean(away_form,'red_for') or 0
        lh=max(.1,(yh+yaa)/2); la=max(.1,(ya+yha)/2); total=lh+la
        for line in (2.5,3.5,4.5,5.5,6.5):
            d=_poisson(total,15); g10.append(_line_pick('Total cartons jaunes',line,sum(d[int(line)+1:])))
        for team,lam in ((home,lh),(away,la)):
            d=_poisson(lam,12)
            for line in (0.5,1.5,2.5,3.5): g10.append(_line_pick(f'Cartons jaunes {team}',line,sum(d[int(line)+1:])))
        for line in (-1.5,-0.5,0.5,1.5):
            g10.append(_pick('Handicap cartons jaunes',f'{home} {line:+g}',_prob(_matrix(lh,la),lambda h,a,l=line:h-a+l>0)))
            g10.append(_pick('Handicap cartons jaunes',f'{away} {-line:+g}',_prob(_matrix(lh,la),lambda h,a,l=line:a-h-l>0)))
        red_lam=(rh+ra)/2
        total_cards=total+red_lam
        for line in (2.5,3.5,4.5,5.5,6.5,7.5):
            d=_poisson(total_cards,16); g10.append(_line_pick('Total cartons (jaunes + rouges)',line,sum(d[int(line)+1:])))
        g10.append(_pick('Présence carton rouge','Au moins un carton rouge',1-exp(-red_lam)))
        g10 += [_pick('Cartons équipe',home,1-exp(-lh)),_pick('Cartons équipe',away,1-exp(-la))]
        frh=_mean(home_form,'first_card_rate'); fra=_mean(away_form,'first_card_rate')
        if frh is not None and fra is not None and frh+fra>0:
            g10 += [_pick('Première équipe avertie',home,frh/(frh+fra)),_pick('Première équipe avertie',away,fra/(frh+fra))]
        lrh=_mean(home_form,'last_card_rate'); lra=_mean(away_form,'last_card_rate')
        if lrh is not None and lra is not None and lrh+lra>0:
            g10 += [_pick('Dernière équipe avertie',home,lrh/(lrh+lra)),_pick('Dernière équipe avertie',away,lra/(lrh+lra))]
        g10_note=f'Cartons estimés à partir des événements de {yn} matchs communs minimum. Les points de cartons ne sont pas calculés car leur barème dépend du règlement Winner.bet.'
    else:
        g10_note='Historique des événements de cartons insuffisant pour calculer ce marché.'

    # 11. Scorers: current lineup players intersected with recent player-stat aggregates.
    lineups=market_data.get('lineups') or {}
    g11=[]
    player_candidates=[]
    for side_name, team_name, form in (('home',home,home_form),('away',away,away_form)):
        side=lineups.get(side_name) or {}
        starters=side.get('starters') or []
        pmap={str(p.get('id')):p for p in (form.get('players') or [])}
        for starter in starters:
            pid=str(starter.get('player_id') or '')
            past=pmap.get(pid)
            if not past or int(past.get('apps',0))<2:
                continue
            apps=max(1,int(past.get('apps',1)))
            xg_rate=float(past.get('xg',0))/apps
            goal_rate=float(past.get('goals',0))/apps
            rate=max(xg_rate,goal_rate*0.65)
            prob=1-exp(-max(0.01,rate))
            player_candidates.append((starter.get('name') or past.get('name'),team_name,prob,rate))
    player_candidates.sort(key=lambda x:x[2],reverse=True)
    for name,team,prob,rate in player_candidates[:8]:
        g11.append(_pick('Buteur à tout moment',f'{name} ({team})',prob,'Estimation à partir des stats individuelles historiques et de la composition annoncée.'))
    if player_candidates:
        home_players=[x for x in player_candidates if x[1]==home]
        away_players=[x for x in player_candidates if x[1]==away]
        if home_players: g11.append(_pick('Buteur équipe domicile',home,1-exp(-sum(x[3] for x in home_players))))
        if away_players: g11.append(_pick('Buteur équipe extérieure',away,1-exp(-sum(x[3] for x in away_players))))
        g11.append(_pick('Aucun buteur','Aucun but dans le match',matrix.get((0,0),0)))
        # first/last scorer are less certain and derived from goal contribution rates
        total_rate=sum(x[3] for x in player_candidates) or 1
        for name,team,prob,rate in player_candidates[:5]:
            g11.append(_pick('Premier buteur',f'{name} ({team})',0.65*rate/total_rate))
            g11.append(_pick('Dernier buteur',f'{name} ({team})',0.65*rate/total_rate))
        lineup_flags=[bool((lineups.get(side) or {}).get('confirmed')) for side in ('home','away')]
        lineup_state='compositions confirmées' if all(lineup_flags) else 'compositions provisoires/prédites pour au moins une équipe'
        g11_note=f'Joueurs présents dans les compositions PitchAPI ({lineup_state}) et statistiques individuelles récentes. Les buteurs prochain/en direct dépendent du score et du temps de jeu.'
    else:
        g11_note='Compositions ou historiques individuels insuffisants. Les marchés buteurs ne sont pas inventés.'

    # 12. Other markets.
    g12=[]
    # Most goals in a half; equal halves; team scores in both/only one half.
    p_first_more=sum(p1*p2 for (h1,a1),p1 in h1_matrix.items() for (h2,a2),p2 in h2_matrix.items() if h1+a1>h2+a2)
    p_second_more=sum(p1*p2 for (h1,a1),p1 in h1_matrix.items() for (h2,a2),p2 in h2_matrix.items() if h2+a2>h1+a1)
    p_equal=max(0,1-p_first_more-p_second_more)
    g12 += [_pick('Mi-temps avec le plus de buts','Première mi-temps',p_first_more),_pick('Mi-temps avec le plus de buts','Deuxième mi-temps',p_second_more),_pick('Mi-temps avec le plus de buts','Nombre égal',p_equal)]
    for team,home_side in ((home,True),(away,False)):
        def team_scored(matrix, idx): return _prob(matrix,lambda h,a:(h if idx else a)>0)
        f=team_scored(h1_matrix,home_side); s=team_scored(h2_matrix,home_side)
        g12 += [_pick('Équipe marque dans les deux mi-temps',team,f*s),_pick('Équipe marque dans une seule mi-temps',team,f*(1-s)+(1-f)*s)]
    g12 += [_pick('Victoire sans encaisser',home,_prob(matrix,lambda h,a:h>a and a==0)),_pick('Victoire sans encaisser',away,_prob(matrix,lambda h,a:a>h and h==0))]
    # First goal time ranges from observed events; only use if event sample is sufficient.
    evn=min(int(home_form.get('events_n',0)),int(away_form.get('events_n',0)))
    if evn>=3:
        # Résultat 1X2 dans les dix premières minutes, dérivé des buts précoces observés.
        h10=max(0.01,((_mean(home_form,'first10_scored') or 0)+(_mean(away_form,'first10_conceded') or 0))/2)
        a10=max(0.01,((_mean(away_form,'first10_scored') or 0)+(_mean(home_form,'first10_conceded') or 0))/2)
        early=_matrix(h10,a10)
        e1,ex,e2=_result_probs(early)
        g12 += [_pick('Résultat 1X2 10 premières minutes',f'1 · {home}',e1),_pick('Résultat 1X2 10 premières minutes','X',ex),_pick('Résultat 1X2 10 premières minutes',f'2 · {away}',e2)]
        mins=(home_form.get('first_goal_minute_avg'),away_form.get('first_goal_minute_avg'))
        if all(x is not None for x in mins):
            avg=(float(mins[0])+float(mins[1]))/2
            # approximate broad interval distribution centred on observed average, explicitly marked.
            weights=[max(.01,exp(-abs(mid-avg)/18)) for mid in (5,15,25,35,45,55,65,75,85)]
            z=sum(weights)
            for label,w in zip(('0-10','11-20','21-30','31-40','41-50','51-60','61-70','71-80','81-90'),weights):
                g12.append(_pick('Temps du premier but',label,w/z,'Approximation à partir des minutes de premiers buts observées.'))
    g12_note='Le résultat 1X2 des dix premières minutes et le temps du premier but sont des estimations basées sur les événements historiques. Le Rest of the Match et le prochain buteur nécessitent un état live et ne sont pas proposés en pré-match.'

    min_n=min(hn,an); quality='bonne' if min_n>=8 else 'moyenne' if min_n>=5 else 'faible'
    groups=[
        _group(1,'Résultat du match',group1,reason),
        _group(2,'Nombre total de buts (Over / Under)',g2,reason),
        _group(3,'Les deux équipes marquent (BTTS)',g3,reason),
        _group(4,'Première mi-temps',g4,f'{h1_method}. Échantillon période : {h1_n}.'),
        _group(5,'Deuxième mi-temps',g5,f'{h2_method}. Échantillon période : {h2_n}.'),
        _group(6,'Score exact',sorted(g6,key=lambda x:x['probability'],reverse=True)[:16],'Distribution de score Poisson ; « autre score » regroupe les scores non listés.'),
        _group(7,'Handicaps',g7,'Handicaps européens en 3 issues et handicaps asiatiques ; les règles de remboursement du bookmaker peuvent différer.'),
        _group(8,'Résultats combinés',sorted(g8,key=lambda x:x['probability'],reverse=True)[:25],'Probabilités conjointes issues de la matrice des scores et des matrices de mi-temps.'),
        _group(9,'Corners',g9,g9_note),
        _group(10,'Cartons',g10,g10_note),
        _group(11,'Buteurs',g11,g11_note),
        _group(12,'Autres marchés',g12,g12_note),
    ]
    all_picks=[p for group in groups for p in group['picks']]
    best=_best(all_picks)
    return {'id':fixture['id'],'home':home,'away':away,'competition':fixture.get('league','Football'),
            'kickoff':fixture.get('kickoff',''),'kickoff_utc':fixture.get('kickoff_utc'),'status':fixture.get('status','unknown'),
            'home_form':home_form,'away_form':away_form,'expected_goals':{'home':round(h_lam,2),'away':round(a_lam,2)},
            'quality':quality,'result_probabilities':{'home':round(ph*100,1),'draw':round(px*100,1),'away':round(pa*100,1)},
            'groups':groups,'best_pick':best,'source':'PitchAPI','method':'Poisson + statistiques d’événements et de joueurs PitchAPI',
            'market_coverage':{'available_groups':sum(g['status']=='available' for g in groups),'total_groups':12},
            'warning':'Estimations statistiques, non garanties. Les marchés indisponibles restent masqués lorsqu’il manque des données réelles.'}
