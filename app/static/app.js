const $ = (s) => document.querySelector(s);
const store = {
  get(k){try{return JSON.parse(localStorage.getItem(k))}catch(e){return null}},
  set(k,v){try{localStorage.setItem(k,JSON.stringify(v))}catch(e){}}
};
const DAY = new Date().toDateString();
if (store.get("elbm_day") !== DAY) { store.set("elbm_day", DAY); store.set("elbm_collected", []); store.set("elbm_analyses", 0); }
let collected = store.get("elbm_collected") || [], analyses = store.get("elbm_analyses") || 0, allMatches = [], combo = null;

$("#today").textContent = new Intl.DateTimeFormat("fr-FR",{weekday:"long",day:"numeric",month:"long",year:"numeric"}).format(new Date());
$("#matchList").insertAdjacentHTML("beforebegin", '<section id="combo"></section>');
$("#filter").insertAdjacentHTML("afterend", '<select id="sortSel"><option value="time">Par heure</option><option value="conf">Par confiance</option></select>');
$("#linkInput").value = store.get("elbm_link") || "https://winner.bet/en/sportsbook/upcoming";

function toast(m){const t=$("#toast");t.textContent=m;t.classList.add("show");setTimeout(()=>t.classList.remove("show"),3500)}
function esc(v){return String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))}
const mins = (k) => { const m = /(\d{1,2}):(\d{2})/.exec(k || ""); return m ? +m[1] * 60 + +m[2] : 9999; };
const TREND = {baisse:"▼ cote en baisse", hausse:"▲ cote en hausse"};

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
    const alts=(p?.alternatives||[]).filter(a=>a.label!=="Sûr").map(a=>`<span class="chip"><b>${esc(a.label)}</b> ${esc(a.selection)} @ ${a.estimated?"~":""}${Number(a.odds).toFixed(2)} · ${esc(a.probability)}%</span>`).join("");
    return `<article class="match-card">
      <div class="match-meta"><span>${esc(m.competition||"Football")}</span><span>${esc(m.kickoff||"Horaire non détecté")}</span></div>
      <div class="teams"><span>${esc(m.home)}</span><span class="vs">VS</span><span>${esc(m.away)}</span></div>
      ${p?probBar(p.probs):""}
      <div class="pick">${p?`<div><div class="pick-label">MEILLEUR PRONOSTIC · RISQUE ${esc(p.risk).toUpperCase()}</div><div class="pick-name">${esc(p.selection)}</div><div class="pick-sub">${esc(p.market)} · ${esc(p.probability)}% ${esc(p.probability_type)}</div></div><div><div class="odd">${p.estimated?"~":""}${Number(p.odds).toFixed(2)}</div><div class="conf conf-${p.risk==="Faible"?"ok":p.risk==="Modéré"?"mid":"high"}">Confiance ${p.confidence}/100</div></div>`:`<div><div class="pick-label">ANALYSE INDISPONIBLE</div><div class="pick-name">Cotes insuffisantes</div></div>`}</div>
      ${alts?`<div class="chips">${alts}</div>`:""}
      ${p?.form_analysis?.used?`<div class="insights"><li><b>Analyse statistique PitchAPI intégrée</b> · ${p.form_analysis.home_matches} matchs domicile et ${p.form_analysis.away_matches} matchs extérieur utilisés · poids statistique ${p.form_analysis.weight_percent}%.</li><li>Buts attendus : ${p.form_analysis.home_expected_goals} – ${p.form_analysis.away_expected_goals} · BTTS estimé ${p.form_analysis.btts_percent}% · Over 2.5 estimé ${p.form_analysis.over25_percent}%.</li></div>`:m.pitchapi_status?`<div class="insights"><li>PitchAPI : ${esc(m.pitchapi_status)}. Pronostic calculé sans la forme statistique.</li></div>`:""}
      ${p&&p.insights.length?`<ul class="insights">${p.insights.map(i=>`<li>${esc(i)}</li>`).join("")}</ul>`:""}
    </article>`;
  }).join("");
}

/* ---------- Étape 1 : visiter ---------- */
$("#visitBtn").addEventListener("click",()=>{
  const raw=$("#linkInput").value.trim();
  let url;
  try{url=new URL(raw);if(!/^https?:$/.test(url.protocol))throw 0}catch(e){toast("Colle d'abord un lien valide (qui commence par https://).");return}
  store.set("elbm_link",url.href);
  window.open(url.href,"_blank","noopener");
});

/* ---------- Étape 2 : analyser ---------- */
function setInfo(t){$("#analyzeInfo").textContent=t}
function refreshButtons(){$("#genBtn").disabled=!collected.length}
async function analyzeText(text){
  if(!text||text.trim().length<50){toast("Rien à analyser : copie d'abord le texte de la page Winner.bet.");return}
  const r=await fetch("/api/parse",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({text})});
  const d=await r.json();
  if(!r.ok)throw new Error("parse");
  const before=new Set(collected.map(m=>m.id));
  const fresh=d.matches.filter(m=>!before.has(m.id)).length;
  const map=new Map(collected.map(m=>[m.id,m]));
  d.matches.forEach(m=>map.set(m.id,m));      // cotes mises à jour si le match existe déjà
  collected=[...map.values()];
  analyses++;
  store.set("elbm_collected",collected);store.set("elbm_analyses",analyses);
  setInfo(d.count?`Analyse n°${analyses} : ${d.count} match(s) reconnu(s), ${fresh} nouveau(x). Total : ${collected.length}. Tu peux analyser encore ou générer les pronostics.`
    :`Analyse n°${analyses} : aucun match reconnu. Vérifie que tu as copié toute la page (Tout sélectionner), avec les lignes « Aujourd'hui » et les cotes.`);
  refreshButtons();
}
$("#analyzeBtn").addEventListener("click",async()=>{
  const b=$("#analyzeBtn");b.disabled=true;
  try{
    let text="";
    try{text=await navigator.clipboard.readText()}catch(e){
      $("#manual").open=true;toast("Lecture automatique refusée : colle le texte dans la zone ci-dessous.");return}
    await analyzeText(text);
  }catch(e){toast("Analyse impossible pour le moment. Réessaie.")}
  finally{b.disabled=false}
});
$("#pasteBtn").addEventListener("click",async()=>{
  try{await analyzeText($("#pasteBox").value);$("#pasteBox").value=""}catch(e){toast("Analyse impossible pour le moment. Réessaie.")}
});
$("#clearBtn").addEventListener("click",()=>{
  collected=[];analyses=0;allMatches=[];combo=null;
  store.set("elbm_collected",[]);store.set("elbm_analyses",0);
  setInfo("Mémoire vidée. Copie la page Winner.bet puis clique sur Analyser.");
  $("#lastUpdate").textContent="—";$("#runStatus").textContent="En attente d'analyse";
  refreshButtons();render();
});

/* ---------- Étape 3 : générer ---------- */
async function generate(silent){
  if(!collected.length){toast("Analyse d'abord au moins une page.");return}
  const b=$("#genBtn");b.disabled=true;b.textContent="Génération...";
  try{
    const matches=collected.map(m=>({id:m.id,home:m.home,away:m.away,competition:m.competition||"",kickoff:m.kickoff||"",
      markets:m.markets.map(x=>({market:x.market,selection:x.selection,odds:Number(x.odds)}))}));
    const r=await fetch("/api/analyze",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({matches})});
    const d=await r.json();
    if(!r.ok)throw new Error("analyze");
    allMatches=d.matches;combo=d.combo;render();
    $("#lastUpdate").textContent=new Date().toLocaleTimeString("fr-FR",{hour:"2-digit",minute:"2-digit"});
    $("#runStatus").textContent=`${analyses} analyse(s) cumulée(s)`;
    $("#notice").textContent=`${d.count} match(s) analysé(s) · PitchAPI intégré dans ${d.pitchapi_used||0} analyse(s). Classement par heure ; change le tri si tu préfères la confiance.`;
    if(!silent){toast(`${d.count} pronostic(s) générés.`);$("#matches").scrollIntoView({behavior:"smooth"})}
  }catch(e){toast("Génération impossible pour le moment. Réessaie.")}
  finally{b.textContent="Générer les pronostics";refreshButtons()}
}
$("#genBtn").addEventListener("click",()=>generate(false));
$("#searchInput").addEventListener("input",render);
$("#filter").addEventListener("change",render);
$("#sortSel").addEventListener("change",render);

refreshButtons();render();
if(collected.length){setInfo(`${analyses} analyse(s) enregistrée(s) aujourd'hui : ${collected.length} match(s) en mémoire.`);generate(true)}
