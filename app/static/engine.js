/* Moteur ELBM PREDICT : lecture du texte Winner.bet + analyse multi-marchés + forme récente (tourne dans le navigateur) */
const Engine=(()=>{
const DATE_RE=/^(?:Aujourd.hui|Today)\s+(\d{1,2}:\d{2})$/i,ODDS_ROW=/^(?:\d+[.,]\d{2}){3}$/,ONE_ODD=/\d+[.,]\d{2}/g,PLUS_ROW=/^\+\d+$/;
const DC={"1X":["1","X"],"X2":["X","2"],"12":["1","2"]};
const strip=s=>(s||"").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g,"");
const clean=s=>strip(s).replace(/[^a-z0-9 ]/g,"").trim();
const riskOf=p=>p>=65?"Faible":p>=45?"Modéré":"Élevé";
const pois=(l,n=12)=>{const a=[Math.exp(-l)];for(let k=1;k<=n;k++)a.push(a[k-1]*l/k);return a};

/* ---------- lecture du texte copié sur Winner.bet ---------- */
const threeOdds=s=>{const v=(s.match(ONE_ODD)||[]).map(x=>parseFloat(x.replace(",",".")));return v.length===3&&v.every(x=>x>=1.01&&x<=1000)?v:null};
function parseText(text){
  const lines=text.split(/\r?\n/).map(x=>x.replace(/\s+/g," ").trim()).filter(Boolean),found=new Map();
  lines.forEach((line,d)=>{
    const m=DATE_RE.exec(line);if(!m)return;
    let comp,home,away,odds;
    if(d>=4&&ODDS_ROW.test(lines[d-1].replace(/ /g,""))){
      odds=threeOdds(lines[d-1].replace(/ /g,""));away=lines[d-2];home=lines[d-3];
      let k=d-4;if(PLUS_ROW.test(lines[k]))k--;comp=k>=0?lines[k]:"";
    }else if(d>=1&&d+9<lines.length&&["v","vs","vs."].includes(lines[d+2].toLowerCase())&&lines[d+4]==="1"&&lines[d+6].toUpperCase()==="X"&&lines[d+8]==="2"){
      odds=threeOdds([lines[d+5],lines[d+7],lines[d+9]].join("").replace(/ /g,""));home=lines[d+1];away=lines[d+3];comp=lines[d-1];
    }
    if(!odds||!home||!away||home===away||home.length>70||away.length>70)return;
    const id=`${home}|${away}|${m[1]}|${comp}`;
    found.set(id,{id,home,away,competition:comp||"",kickoff:m[1],markets:[
      {market:"1X2",selection:home,odds:odds[0]},{market:"1X2",selection:"Match nul",odds:odds[1]},{market:"1X2",selection:away,odds:odds[2]}]});
  });
  const matches=[...found.values()];return{count:matches.length,matches};
}

/* ---------- forme des 10 derniers matchs ---------- */
function parseForm(text){
  const t=(text||"").trim();if(!t)return null;
  const sc=[...t.matchAll(/(\d+)\s*[-:–—]\s*(\d+)/g)].slice(0,10).map(x=>[+x[1],+x[2]]);
  let res;
  if(sc.length){
    res=sc.map(([a,b])=>a>b?"W":a===b?"D":"L");
    return{n:sc.length,goals:true,scored:sc.reduce((s,x)=>s+x[0],0)/sc.length,conceded:sc.reduce((s,x)=>s+x[1],0)/sc.length,ppg:pts(res)/res.length};
  }
  const up=t.toUpperCase().replace(/[^A-Z]/g,""),eng=/[WL]/.test(up),map=eng?{W:"W",D:"D",L:"L",N:"D",X:"D"}:{V:"W",N:"D",D:"L",X:"D"};
  res=[...up].map(c=>map[c]).filter(Boolean).slice(0,10);
  return res.length?{n:res.length,goals:false,ppg:pts(res)/res.length}:null;
}
const pts=r=>r.reduce((s,x)=>s+(x==="W"?3:x==="D"?1:0),0);

function buildModel(fh,fa,fair){
  const M={w:0,lh:null,la:null,p1x2:null};
  if(!fh||!fa||Math.min(fh.n,fa.n)<3)return M;
  const conf=Math.min(1,Math.min(fh.n,fa.n)/10);
  if(fh.goals&&fa.goals){
    const lh=Math.max(0.2,(fh.scored+fa.conceded)/2*1.08),la=Math.max(0.2,(fa.scored+fh.conceded)/2*0.94),ph=pois(lh),pa=pois(la);
    let p1=0,pX=0,p2=0;
    ph.forEach((a,i)=>pa.forEach((b,j)=>{const p=a*b;i>j?p1+=p:i===j?pX+=p:p2+=p}));
    const s=p1+pX+p2;Object.assign(M,{lh,la,p1x2:{"1":p1/s,X:pX/s,"2":p2/s},w:0.4*conf});
    if(fh.st&&fa.st){   // statistiques réelles des 10 derniers matchs (API-Football)
      const a=fh.st,b=fa.st,av=k=>((a[k]||0)+(b[k]||0))/2,t1=(a.h1||0)+(b.h1||0),t2=(a.h2||0)+(b.h2||0);
      M.emp={btts:av("btts"),over15:av("over15"),over25:av("over25"),over35:av("over35"),h1more:av("h1more"),eq:av("eq"),h2more:av("h2more"),
        half:(a.hn||0)>=3&&(b.hn||0)>=3,h1share:t1+t2>0?t1/(t1+t2):0.45};
    }
  }else{
    const d=(fh.ppg-fa.ppg)/3,b=fair||{"1":0.40,X:0.27,"2":0.33},p1=b["1"]*(1+0.3*d),p2=b["2"]*(1-0.3*d),s=p1+b.X+p2;
    Object.assign(M,{p1x2:{"1":p1/s,X:b.X/s,"2":p2/s},w:0.2*conf});
  }
  return M;
}

/* ---------- reconnaissance des marchés ---------- */
function kindOf(name){
  const m=strip(name);
  if(/half|corner|handicap/.test(m))return"other";
  if(m.includes("mi-temps")||m.includes("most goals"))return"half";
  if(m.includes("double chance"))return"dc";
  if(m.includes("both teams")||m.includes("gg/ng")||m.includes("deux equipes"))return"btts";
  if(m.includes("over/under")||m.includes("plus/moins")||m.includes("total goals"))return"ou";
  if(/1x2|match result|full time|cotes principales/.test(m))return"1x2";
  return"other";
}
function roleOf(sel,home,away){
  const s=clean(sel),h=clean(home),a=clean(away);
  if(["x","draw","nul","match nul"].includes(s)||s.includes("draw"))return"X";
  if(s==="1"||s==="home"||(h&&s.includes(h)))return"1";
  if(s==="2"||s==="away"||(a&&s.includes(a)))return"2";
  return null;
}
function dcRole(sel,home,away){
  const s=clean(sel),c=s.replace(/ /g,""),h=clean(home),a=clean(away);
  if(c==="1x"||c==="x1")return"1X";if(c==="x2"||c==="2x")return"X2";if(c==="12")return"12";
  if(h&&s.includes(h)&&s.includes("draw"))return"1X";if(a&&s.includes(a)&&s.includes("draw"))return"X2";
  if(h&&a&&s.includes(h)&&s.includes(a))return"12";return null;
}
const halfRole=s=>{const t=strip(s);if(/egal|equal|nul|draw|tie/.test(t))return"EQ";if(/(^|\W)(1re|1ere|1er|1st|first|premi)/.test(t))return"H1";if(/(^|\W)(2e|2eme|2nd|second|deux)/.test(t))return"H2";return null};

function modelProb(kind,market,sel,home,away,M){
  if(!M.w)return null;
  if(kind==="1x2"){const r=roleOf(sel,home,away);return r?M.p1x2[r]:null}
  if(kind==="dc"){const r=dcRole(sel,home,away);return r?DC[r].reduce((s,x)=>s+M.p1x2[x],0):null}
  if(M.lh===null)return null;
  const lh=M.lh,la=M.la;
  if(kind==="btts"){let yes=(1-Math.exp(-lh))*(1-Math.exp(-la));if(M.emp)yes=0.5*yes+0.5*M.emp.btts;const s=clean(sel);return["oui","yes","gg"].includes(s)?yes:["non","no","ng"].includes(s)?1-yes:null}
  if(kind==="ou"){
    const mm=/(\d+(?:[.,]\d+)?)/.exec(market+" "+sel);if(!mm)return null;
    const line=parseFloat(mm[1].replace(",","."));if(line%1!==0.5)return null;
    const pm=pois(lh+la,20);let over=1-pm.slice(0,Math.floor(line)+1).reduce((a,b)=>a+b,0);
    const sl=sel.toLowerCase(),key={1.5:"over15",2.5:"over25",3.5:"over35"}[line];
    if(M.emp&&key)over=0.5*over+0.5*M.emp[key];
    return/plus|over|^\+/.test(sl)?over:/moins|under|^-/.test(sl)?1-over:null;
  }
  if(kind==="half"){
    const r=halfRole(sel);if(!r)return null;
    const t=lh+la,sh=M.emp&&M.emp.half?M.emp.h1share:0.45,p1=pois(sh*t),p2=pois((1-sh)*t);let a=0,e=0,b=0;
    p1.forEach((x,i)=>p2.forEach((y,j)=>{const p=x*y;i>j?a+=p:i===j?e+=p:b+=p}));
    const s=a+e+b;let q={H1:a/s,EQ:e/s,H2:b/s};
    if(M.emp&&M.emp.half)q={H1:0.5*q.H1+0.5*M.emp.h1more,EQ:0.5*q.EQ+0.5*M.emp.eq,H2:0.5*q.H2+0.5*M.emp.h2more};
    return q[r];
  }
  return null;
}

/* ---------- analyse d'un match : UN seul pronostic ---------- */
function analyzeOne(m){
  const home=m.home,away=m.away,groups=new Map(),seen=new Set();
  for(const it of m.markets||[]){
    const odd=Number(it.odds);if(!(odd>=1.01&&odd<=1000))continue;
    const name=(it.market||"Marché").trim(),sel=(it.selection||"Issue").trim(),key=name+"|"+sel;
    if(seen.has(key))continue;seen.add(key);if(!groups.has(name))groups.set(name,[]);groups.get(name).push({selection:sel,odds:odd});
  }
  let fair=null,fairMargin=null;
  for(const[name,outs]of groups){
    if(kindOf(name)!=="1x2"||outs.length!==3)continue;
    const roles={};outs.forEach(o=>{const r=roleOf(o.selection,home,away);if(r)roles[r]=o});
    if(Object.keys(roles).length!==3)continue;
    let t=0;const inv={};for(const r in roles){inv[r]=1/roles[r].odds;t+=inv[r]}
    fair={};for(const r in inv)fair[r]=inv[r]/t;fairMargin=t-1;break;
  }
  const fromStats=s=>s&&s.n>=1?{n:s.n,goals:true,scored:s.scored,conceded:s.conceded,ppg:s.ppg,st:s}:null;
  const fh=parseForm(m.form_home)||fromStats(m.form_stats&&m.form_stats.home),fa=parseForm(m.form_away)||fromStats(m.form_stats&&m.form_stats.away),M=buildModel(fh,fa,fair),cands=[];
  const NEED={"1x2":3,dc:3,half:3,ou:2,btts:2};
  for(const[name,outs]of groups){
    const kind=kindOf(name),inv=outs.map(o=>1/o.odds),total=inv.reduce((a,b)=>a+b,0);
    const complete=NEED[kind]?outs.length===NEED[kind]:outs.length>=2,denom=kind==="dc"?total/2:total,margin=complete?denom-1:null;
    outs.forEach((o,i)=>{
      let pm=(complete?inv[i]/denom:inv[i])*100,edge=null;
      if(kind==="dc"&&fair){const r=dcRole(o.selection,home,away);if(r){const fp=DC[r].reduce((s,x)=>s+fair[x],0);pm=fp*100;edge=o.odds*fp-1}}
      let prob=pm,mp=null,agree=0;const pmod=modelProb(kind,name,o.selection,home,away,M);
      if(pmod!==null){mp=pmod*100;prob=(1-M.w)*pm+M.w*mp;const d=Math.abs(pm-mp);agree=d<8?1:d>15?-1:0}
      let conf=prob;
      if(!complete)conf-=12;
      if(margin!==null&&margin>0.08)conf-=(margin-0.08)*100;
      if(edge!==null&&edge>0.02)conf+=4;
      conf+=agree===1?3:agree===-1?-6:0;
      cands.push({market:name,selection:o.selection,odds:o.odds,probability:+prob.toFixed(1),confidence:Math.round(Math.max(5,Math.min(95,conf))),
        risk:riskOf(prob),edge,complete,agree,market_prob:+pm.toFixed(1),model_prob:mp===null?null:+mp.toFixed(1)});
    });
  }
  if(fair&&![...groups.keys()].some(n=>kindOf(n)==="dc")&&Math.max(...Object.values(fair))<0.55){
    const k=1+fairMargin,names={"1X":`${home} ou Match nul`,X2:`Match nul ou ${away}`,"12":`${home} ou ${away}`},pen=Math.max(0,fairMargin-0.08)*100;
    for(const[label,roles]of Object.entries(DC)){
      const fp=roles.reduce((s,r)=>s+fair[r],0)*100,est=100/(fp*k);if(est<1.10)continue;
      let prob=fp,agree=0;
      if(M.w){const mp=roles.reduce((s,r)=>s+M.p1x2[r],0)*100,d=Math.abs(fp-mp);prob=(1-M.w)*fp+M.w*mp;agree=d<8?1:d>15?-1:0}
      cands.push({market:"Double chance (cote estimée)",selection:names[label],odds:+est.toFixed(2),probability:+prob.toFixed(1),
        confidence:Math.round(Math.max(5,Math.min(95,prob-pen+(agree===1?3:agree===-1?-6:0)))),risk:riskOf(prob),edge:null,complete:true,estimated:true,agree});
    }
  }
  if(!cands.length)return null;
  const top=Math.max(...cands.map(c=>c.confidence)),near=cands.filter(c=>c.confidence>=top-4&&c.odds>=1.20);
  const safe=near.length?near.reduce((a,c)=>c.odds>a.odds?c:a):cands.reduce((a,c)=>c.confidence>a.confidence?c:a);
  const ins=[];
  let probs=null;
  if(fair){
    const b=M.w&&M.p1x2?{"1":(1-M.w)*fair["1"]+M.w*M.p1x2["1"],X:(1-M.w)*fair.X+M.w*M.p1x2.X,"2":(1-M.w)*fair["2"]+M.w*M.p1x2["2"]}:fair;
    probs={home:+(b["1"]*100).toFixed(1),draw:+(b.X*100).toFixed(1),away:+(b["2"]*100).toFixed(1)};
    const ti=["1","X","2"].reduce((a,r)=>b[r]>b[a]?r:a,"1");
    if(b[ti]>=0.65)ins.push(`Net favori : ${ti==="1"?home:ti==="2"?away:"le nul"}.`);else if(b[ti]<0.42)ins.push("Match très ouvert : aucune issue ne domine, prudence.");
    if(b.X>=0.30)ins.push(`Risque de match nul élevé (${probs.draw} %).`);
    if(fairMargin>0.10)ins.push(`Marge du bookmaker élevée (${Math.round(fairMargin*100)} %) : cotes moins fiables.`);
  }
  if(M.lh!==null)ins.push(`Forme récente : ${home} ${fh.scored.toFixed(1)} buts marqués et ${fh.conceded.toFixed(1)} encaissés par match (${fh.n} matchs) ; ${away} ${fa.scored.toFixed(1)} et ${fa.conceded.toFixed(1)} (${fa.n} matchs).`);
  else if(M.w)ins.push("Forme récente prise en compte (résultats sans scores) : effet limité au 1X2 et à la double chance.");
  else if(fh||fa)ins.push("Forme ignorée : renseigne les deux clubs (au moins 3 matchs chacun).");
  if(safe.agree===1)ins.push("Les cotes et la forme récente vont dans le même sens.");
  if(safe.agree===-1)ins.push("Les cotes et la forme récente se contredisent : prudence.");
  if(safe.estimated)ins.push("Cote Double chance estimée à partir du 1X2 : vérifie la cote réelle sur Winner.bet.");
  if(safe.odds<1.20)ins.push("Cote très basse : issue probable mais gain minime.");
  if(!safe.complete)ins.push("Marché incomplet : fiabilité réduite.");
  return{...safe,probs,insights:ins,alternatives:[],probability_type:"estimée",
    basis:`${groups.size} marché(s) analysé(s)${M.w?" + forme des derniers matchs":""}`};
}
function analyze(matches){
  const items=matches.map(m=>({...m,best_pick:analyzeOne(m)}));
  const pool=items.filter(m=>m.best_pick&&!m.best_pick.estimated&&m.best_pick.odds>=1.25&&m.best_pick.confidence>=60).sort((a,b)=>b.best_pick.confidence-a.best_pick.confidence).slice(0,3);
  const combo=pool.length>=2?{legs:pool.map(m=>({match:`${m.home} - ${m.away}`,selection:m.best_pick.selection,market:m.best_pick.market,odds:m.best_pick.odds,confidence:m.best_pick.confidence})),
    total_odds:+pool.reduce((a,m)=>a*m.best_pick.odds,1).toFixed(2),probability:+(pool.reduce((a,m)=>a*m.best_pick.probability/100,1)*100).toFixed(1),
    warning:"Un combiné multiplie les risques : une seule erreur perd tout."}:null;
  return{count:items.length,matches:items,combo};
}
return{parseText,analyze,parseForm};
})();
if(typeof module!=="undefined")module.exports=Engine;
