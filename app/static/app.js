const $ = (s) => document.querySelector(s);
const store = {
  get(k){try{return JSON.parse(localStorage.getItem(k))}catch(e){return null}},
  set(k,v){try{localStorage.setItem(k,JSON.stringify(v))}catch(e){}}
};
const DAY = new Date().toDateString();
if (store.get("elbm_day") !== DAY) { store.set("elbm_day", DAY); store.set("elbm_collected", []); store.set("elbm_analyses", 0); }
let collected = store.get("elbm_collected") || [], analyses = store.get("elbm_analyses") || 0, allMatches = [], combo = null;

const AUTO_FORMS = window.AUTO_FORMS !== false;
let formsCache = store.get("elbm_forms") || {}, formsRunning = false;
const FORM_TTL = 12 * 3600 * 1000;
const formOf = (id) => { const c = id && formsCache[id]; return c && Date.now() - c.t < FORM_TTL ? c.f : null; };

$("#today").textContent = new Intl.DateTimeFormat("fr-FR",{weekday:"long",day:"numeric",month:"long",year:"numeric"}).format(new Date());
$("#matchList").insertAdjacentHTML("beforebegin", '<section id="combo"></section>');
$("#filter").insertAdjacentHTML("afterend", '<select id="sortSel"><option value="time">Par heure</option><option value="conf">Par confiance</option></select>');
$("#linkInput").value = store.get("elbm_link") || "https://winner.bet/en/sportsbook/upcoming";

function toast(m){const t=$("#toast");t.textContent=m;t.classList.add("show");setTimeout(()=>t.classList.remove("show"),3500)}
function esc(v){return String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))}
const mins = (k) => { const m = /(\d{1,2}):(\d{2})/.exec(k || ""); return m ? +m[1] * 60 + +m[2] : 9999; };

/* ---------- cotes supplémentaires saisies par l'utilisateur ---------- */
function buildMarkets(m){
  const out = m.markets.map(x => ({market:x.market, selection:x.selection, odds:Number(x.odds)}));
  const e = m.extra || {}, num = (v) => { const n = parseFloat(String(v ?? "").replace(",", ".")); return n >= 1.01 ? n : null; };
  const add = (market, pairs) => { const vals = pairs.map(([s, v]) => [s, num(v)]); if (vals.every(([, n]) => n)) vals.forEach(([s, n]) => out.push({market, selection:s, odds:n})); };
  const line = parseFloat(String(e.ou?.line ?? "2.5").replace(",", "."));
  if (!isNaN(line)) add(`Over/Under ${line}`, [[`Plus de ${line}`, e.ou?.over], [`Moins de ${line}`, e.ou?.under]]);
  add("Mi-temps avec le plus de buts", [["1re mi-temps", e.half?.h1], ["2e mi-temps", e.half?.h2], ["Égalité", e.half?.eq]]);
  add("Double chance", [["1X", e.dc?.x1], ["X2", e.dc?.x2], ["12", e.dc?.x12]]);
  add("Les deux équipes marquent", [["Oui", e.btts?.yes], ["Non", e.btts?.no]]);
  return out;
}
function formLine(name, s){
  if(!s||!s.n)return "";
  const pc=(x)=>Math.round(x*100)+"%", f1=(x)=>Number(x).toFixed(1);
  return `<div class="fline"><b>${esc(name)}</b> · ${s.wins}V ${s.draws}N ${s.losses}D (${esc(s.results)}, du plus récent au plus ancien)<br>
  ${f1(s.scored)} buts marqués et ${f1(s.conceded)} encaissés par match · plus de 2.5 buts : ${pc(s.over25)} · les deux marquent : ${pc(s.btts)}
  ${s.hn>=3?`<br>Mi-temps : 1re ${f1(s.h1)} buts, 2e ${f1(s.h2)} buts par match · la 2e a plus de buts dans ${pc(s.h2more)} des matchs, la 1re dans ${pc(s.h1more)}`:""}</div>`;
}
function formBox(m){
  const fs=m.form_stats||{},a=formLine(m.home,fs.home),b=formLine(m.away,fs.away);
  const unk=AUTO_FORMS&&m.home_id===null?'<div class="fline">Clubs introuvables sur API-Football : saisis la forme à la main ci-dessous.</div>':"";
  return a||b||unk?`<div class="formbox"><div class="eyebrow">FORME · 10 DERNIERS MATCHS</div>${a}${b}${unk}</div>`:"";
}
function editor(m){
  const x = m.extra || {}, v = (g, k, d = "") => esc((x[g] || {})[k] ?? d);
  const inp = (f, ph, val) => `<input data-f="${f}" inputmode="decimal" placeholder="${ph}" value="${val}">`;
  return `<details class="editor" data-id="${esc(m.id)}"><summary>＋ Ajouter d'autres cotes et la forme des 10 derniers matchs</summary>
  <div class="eg">
    <fieldset><legend>Plus / Moins de buts</legend>${inp("ou.line","Ligne",v("ou","line","2.5"))}${inp("ou.over","Cote Plus",v("ou","over"))}${inp("ou.under","Cote Moins",v("ou","under"))}</fieldset>
    <fieldset><legend>Mi-temps avec le plus de buts</legend>${inp("half.h1","1re",v("half","h1"))}${inp("half.h2","2e",v("half","h2"))}${inp("half.eq","Égalité",v("half","eq"))}</fieldset>
    <fieldset><legend>Double chance</legend>${inp("dc.x1","1X",v("dc","x1"))}${inp("dc.x2","X2",v("dc","x2"))}${inp("dc.x12","12",v("dc","x12"))}</fieldset>
    <fieldset><legend>Les deux équipes marquent</legend>${inp("btts.yes","Oui",v("btts","yes"))}${inp("btts.no","Non",v("btts","no"))}</fieldset>
    <fieldset class="col"><legend>Forme : 10 derniers matchs (buts marqués-encaissés)</legend>
      <textarea data-f="form.home" rows="2" placeholder="${esc(m.home)} — ex : 2-1 0-0 3-2 1-1 …">${v("form","home")}</textarea>
      <textarea data-f="form.away" rows="2" placeholder="${esc(m.away)} — ex : 0-1 2-2 1-0 0-0 …">${v("form","away")}</textarea></fieldset>
  </div>
  <small class="hint">Remplis tous les champs d'un marché (ou aucun). Pour la forme, écris les scores comme ils sont affichés (buts du club en premier), ou seulement V N D (victoire, nul, défaite).</small>
  <button class="primary apply" type="button">Recalculer le pronostic</button></details>`;
}

/* ---------- affichage ---------- */
function probBar(pr){
  if(!pr) return "";
  return `<div class="pbar"><span class="h" style="width:${pr.home}%"></span><span class="d" style="width:${pr.draw}%"></span><span class="a" style="width:${pr.away}%"></span></div>
  <div class="plabels"><span>1 · ${pr.home}%</span><span>X · ${pr.draw}%</span><span>2 · ${pr.away}%</span></div>`;
}
function renderCombo(){
  const el=$("#combo");
  if(!combo){el.innerHTML="";return}
  el.innerHTML=`<div class="combo"><div class="eyebrow">COMBINÉ DU JOUR · SÉLECTIONS LES PLUS FIABLES</div>
  ${combo.legs.map(l=>`<div class="leg"><span>${esc(l.match)}<small>${esc(l.market)} · ${esc(l.selection)}</small></span><b>${Number(l.odds).toFixed(2)}</b></div>`).join("")}
  <div class="leg total"><span>Cote totale · probabilité estimée ${combo.probability}%</span><b>${combo.total_odds}</b></div>
  <small>${esc(combo.warning)}</small></div>`;
}
function render(){
  const q=$("#searchInput").value.trim().toLowerCase(), filter=$("#filter").value, sort=$("#sortSel").value;
  const rows=allMatches.filter(m=>(!q||`${m.home} ${m.away} ${m.competition}`.toLowerCase().includes(q))&&(filter==="all"||m.best_pick))
    .sort((a,b)=>sort==="conf"?(b.best_pick?.confidence??-1)-(a.best_pick?.confidence??-1):mins(a.kickoff)-mins(b.kickoff)||(b.best_pick?.confidence??-1)-(a.best_pick?.confidence??-1));
  $("#matchCount").textContent=allMatches.length||"—";
  $("#pickCount").textContent=allMatches.length?allMatches.filter(m=>m.best_pick).length:"—";
  renderCombo();
  if(!rows.length){$("#matchList").innerHTML=`<div class="empty">${allMatches.length?"Aucun match ne correspond à ta recherche.":"Aucun pronostic pour l'instant. Suis les étapes 1 à 3 ci-dessus."}</div>`;return}
  $("#matchList").innerHTML=rows.map(m=>{
    const p=m.best_pick;
    return `<article class="match-card">
      <div class="match-meta"><span>${esc(m.competition||"Football")}</span><span>${esc(m.kickoff||"Horaire non détecté")}</span></div>
      <div class="teams"><span>${esc(m.home)}</span><span class="vs">VS</span><span>${esc(m.away)}</span></div>
      ${p?probBar(p.probs):""}
      <div class="pick">${p?`<div><div class="pick-label">PRONOSTIC · RISQUE ${esc(p.risk).toUpperCase()}</div><div class="pick-name">${esc(p.selection)}</div><div class="pick-sub">${esc(p.market)} · ${esc(p.probability)}% · ${esc(p.basis)}</div></div><div><div class="odd">${p.estimated?"~":""}${Number(p.odds).toFixed(2)}</div><div class="conf conf-${p.risk==="Faible"?"ok":p.risk==="Modéré"?"mid":"high"}">Confiance ${p.confidence}/100</div></div>`:`<div><div class="pick-label">ANALYSE INDISPONIBLE</div><div class="pick-name">Cotes insuffisantes</div></div>`}</div>
      ${p&&p.insights.length?`<ul class="insights">${p.insights.map(i=>`<li>${esc(i)}</li>`).join("")}</ul>`:""}
      ${formBox(m)}
      ${editor(m)}
    </article>`;
  }).join("");
}
$("#matchList").addEventListener("click",(e)=>{
  const b=e.target.closest(".apply");if(!b)return;
  const box=b.closest(".editor"),m=collected.find(x=>x.id===box.dataset.id);if(!m)return;
  const extra={};
  box.querySelectorAll("[data-f]").forEach(el=>{const[g,k]=el.dataset.f.split(".");(extra[g]=extra[g]||{})[k]=el.value.trim()});
  m.extra=extra;store.set("elbm_collected",collected);
  generate(true).then(()=>toast("Pronostic recalculé."));
});

/* ---------- Étape 1 : visiter ---------- */
$("#visitBtn").addEventListener("click",(e)=>{
  const raw=$("#linkInput").value.trim();
  let url;
  try{url=new URL(raw);if(!/^https?:$/.test(url.protocol))throw 0}catch(err){e.preventDefault();toast("Colle d'abord un lien valide (qui commence par https://).");return}
  store.set("elbm_link",url.href);
  e.currentTarget.href=url.href;
  $("#visitHint").innerHTML=`Si rien ne s'ouvre, copie ce lien et ouvre-le dans ton navigateur : <b>${esc(url.href)}</b>`;
});

/* ---------- Étape 2 : analyser ---------- */
function setInfo(t){$("#analyzeInfo").textContent=t}
function refreshButtons(){$("#genBtn").disabled=!collected.length}
async function analyzeText(text){
  if(!text||text.trim().length<50){toast("Rien à analyser : copie d'abord le texte de la page Winner.bet.");return}
  const d=Engine.parseText(text);
  const before=new Set(collected.map(m=>m.id)), fresh=d.matches.filter(m=>!before.has(m.id)).length;
  const map=new Map(collected.map(m=>[m.id,m]));
  d.matches.forEach(m=>map.set(m.id,{...(map.get(m.id)||{}),...m}));   // garde les cotes et la forme ajoutées
  collected=[...map.values()];analyses++;
  store.set("elbm_collected",collected);store.set("elbm_analyses",analyses);
  setInfo(d.count?`Analyse n°${analyses} : ${d.count} match(s) reconnu(s), ${fresh} nouveau(x). Total : ${collected.length}. Tu peux analyser encore ou générer les pronostics.`
    :`Analyse n°${analyses} : aucun match reconnu. Vérifie que tu as copié toute la page (Tout sélectionner), avec les lignes « Aujourd'hui » et les cotes.`);
  refreshButtons();
}
$("#analyzeBtn").addEventListener("click",async()=>{
  const b=$("#analyzeBtn");b.disabled=true;
  try{
    let text="";
    try{text=await navigator.clipboard.readText()}catch(e){$("#manual").open=true;toast("Lecture automatique refusée : colle le texte dans la zone ci-dessous.");return}
    await analyzeText(text);
  }catch(e){toast("Analyse impossible pour le moment. Réessaie.")}
  finally{b.disabled=false}
});
$("#pasteBtn").addEventListener("click",async()=>{
  try{await analyzeText($("#pasteBox").value);$("#pasteBox").value=""}catch(e){toast("Analyse impossible pour le moment. Réessaie.")}
});
$("#clearBtn").addEventListener("click",()=>{
  collected=[];analyses=0;allMatches=[];combo=null;formsCache={};store.set("elbm_forms",{});
  store.set("elbm_collected",[]);store.set("elbm_analyses",0);
  setInfo("Mémoire vidée. Copie la page Winner.bet puis clique sur Analyser.");
  $("#lastUpdate").textContent="—";$("#runStatus").textContent="En attente d'analyse";
  refreshButtons();render();
});

/* ---------- Forme des 10 derniers matchs (API-Football, via ton serveur) ---------- */
async function loadForms(){
  if(formsRunning||!collected.length)return;
  formsRunning=true;const note=(t)=>{$("#notice").textContent=t};
  try{
    const todo=collected.filter(m=>m.home_id===undefined);
    if(todo.length){
      note("Recherche des clubs sur API-Football…");
      const r=await fetch("/api/forms/resolve",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({matches:todo.map(m=>({id:m.id,home:m.home,away:m.away,competition:m.competition||""}))})});
      const d=await r.json().catch(()=>({}));
      if(!r.ok)throw new Error(d.detail||"service indisponible.");
      todo.forEach(m=>{const x=d.resolved[m.id];m.home_id=x?x.home_id:null;m.away_id=x?x.away_id:null});
      store.set("elbm_collected",collected);
    }
    const ids=[...new Set(collected.flatMap(m=>[m.home_id,m.away_id]).filter(Boolean))].filter(id=>!formOf(id));
    for(let i=0;i<ids.length;i++){
      note(`Forme des clubs (API-Football) : ${i+1}/${ids.length}… (environ 7 s par club)`);
      const r=await fetch("/api/forms/team?id="+ids[i]),d=await r.json().catch(()=>({}));
      if(!r.ok)throw new Error(d.detail||"service indisponible.");
      formsCache[ids[i]]={t:Date.now(),f:d.form};store.set("elbm_forms",formsCache);
      if((i+1)%4===0)await generate(true);
    }
    formsRunning=false;await generate(true);
    const found=collected.filter(m=>m.home_id&&m.away_id).length;
    note(`Pronostics mis à jour avec la forme des 10 derniers matchs (${found}/${collected.length} matchs trouvés sur API-Football).`);
  }catch(e){
    formsRunning=false;
    note(`Forme automatique indisponible : ${e.message} Les pronostics utilisent seulement les cotes et la forme saisie à la main.`);
  }finally{formsRunning=false}
}

/* ---------- Étape 3 : générer ---------- */
async function generate(silent){
  if(!collected.length){toast("Analyse d'abord au moins une page.");return}
  const b=$("#genBtn");b.disabled=true;b.textContent="Génération...";
  try{
    const matches=collected.map(m=>({id:m.id,home:m.home,away:m.away,competition:m.competition||"",kickoff:m.kickoff||"",
      home_id:m.home_id,away_id:m.away_id,markets:buildMarkets(m),form_stats:{home:formOf(m.home_id),away:formOf(m.away_id)},form_home:m.extra?.form?.home||"",form_away:m.extra?.form?.away||"",extra:m.extra||{}}));
    const d=Engine.analyze(matches);
    allMatches=d.matches;combo=d.combo;render();
    $("#lastUpdate").textContent=new Date().toLocaleTimeString("fr-FR",{hour:"2-digit",minute:"2-digit"});
    $("#runStatus").textContent=`${analyses} analyse(s) cumulée(s)`;
    if(!formsRunning)$("#notice").textContent=`${d.count} match(s) analysé(s). Sous chaque match, tu peux ajouter d'autres cotes et la forme récente, puis recalculer.`;
    if(!silent){toast(`${d.count} pronostic(s) générés.`);$("#matches").scrollIntoView({behavior:"smooth"});if(AUTO_FORMS)loadForms()}
  }catch(e){toast("Génération impossible pour le moment. Réessaie.")}
  finally{b.textContent="Générer les pronostics";refreshButtons()}
}
$("#genBtn").addEventListener("click",()=>generate(false));
$("#searchInput").addEventListener("input",render);
$("#filter").addEventListener("change",render);
$("#sortSel").addEventListener("change",render);

refreshButtons();render();
if(collected.length){setInfo(`${analyses} analyse(s) enregistrée(s) aujourd'hui : ${collected.length} match(s) en mémoire.`);generate(true)}
