const $ = (s) => document.querySelector(s);
let allMatches = [], combo = null;
$("#today").textContent = new Intl.DateTimeFormat("fr-FR",{weekday:"long",day:"numeric",month:"long",year:"numeric"}).format(new Date());
$("#matchList").insertAdjacentHTML("beforebegin", '<section id="combo"></section>');
function toast(m){const t=$("#toast");t.textContent=m;t.classList.add("show");setTimeout(()=>t.classList.remove("show"),3200)}
function esc(v){return String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))}
const TREND={baisse:"▼ cote en baisse",hausse:"▲ cote en hausse"};
function probBar(pr){
  if(!pr)return "";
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
  const q=$("#searchInput").value.trim().toLowerCase(), filter=$("#filter").value;
  const rows=allMatches.filter(m=>(!q||`${m.home} ${m.away} ${m.competition}`.toLowerCase().includes(q))&&(filter==="all"||m.best_pick))
    .sort((a,b)=>(b.best_pick?.confidence??-1)-(a.best_pick?.confidence??-1));
  $("#matchCount").textContent=allMatches.length;
  $("#pickCount").textContent=allMatches.filter(m=>m.best_pick).length;
  renderCombo();
  if(!rows.length){$("#matchList").innerHTML=`<div class="empty">${allMatches.length?"Aucun match ne correspond à ta recherche.":"Aucun match enregistré. Lance une récupération depuis Winner.bet."}</div>`;return}
  $("#matchList").innerHTML=rows.map(m=>{
    const p=m.best_pick;
    const alts=(p?.alternatives||[]).filter(a=>a.label!=="Sûr").map(a=>`<span class="chip"><b>${esc(a.label)}</b> ${esc(a.selection)} @ ${Number(a.odds).toFixed(2)} · ${esc(a.probability)}%</span>`).join("");
    return `<article class="match-card">
      <div class="match-meta"><span>${esc(m.competition||"Football")}</span><span>${esc(m.kickoff||"Horaire non détecté")}</span></div>
      <div class="teams"><span>${esc(m.home)}</span><span class="vs">VS</span><span>${esc(m.away)}</span></div>
      ${p?probBar(p.probs):""}
      <div class="pick">${p?`<div><div class="pick-label">PRONOSTIC SÛR · RISQUE ${esc(p.risk).toUpperCase()}</div><div class="pick-name">${esc(p.selection)}</div><div class="pick-sub">${esc(p.market)} · ${esc(p.probability)}% ${esc(p.probability_type)}${p.trend&&TREND[p.trend]?` · ${TREND[p.trend]}`:""}</div></div><div><div class="odd">${Number(p.odds).toFixed(2)}</div><div class="conf conf-${p.risk==="Faible"?"ok":p.risk==="Modéré"?"mid":"high"}">Confiance ${p.confidence}/100</div></div>`:`<div><div class="pick-label">ANALYSE INDISPONIBLE</div><div class="pick-name">Cotes insuffisantes</div><div class="pick-sub">Marchés non détectés correctement</div></div>`}</div>
      ${alts?`<div class="chips">${alts}</div>`:""}
      ${p&&p.insights.length?`<ul class="insights">${p.insights.map(i=>`<li>${esc(i)}</li>`).join("")}</ul>`:""}
    </article>`;
  }).join("");
}
async function load(){
  try{
    const data=await fetch("/api/matches").then(r=>r.json());allMatches=data.matches||[];combo=data.combo;render();
    const s=await fetch("/api/status").then(x=>x.json());
    if(s.last_run){$("#lastUpdate").textContent=new Date(s.last_run.finished_at).toLocaleTimeString("fr-FR",{hour:"2-digit",minute:"2-digit"});$("#runStatus").textContent=s.last_run.status==="success"?`Mise à jour auto toutes les ${s.interval_minutes} min`:s.last_run.message||s.last_run.status}
  }catch(e){$("#notice").textContent="Impossible de contacter le serveur."}
}
$("#refreshBtn").addEventListener("click",async()=>{
  const b=$("#refreshBtn");b.disabled=true;b.innerHTML="<span>◌</span> Récupération...";
  $("#notice").textContent="Ouverture de Winner.bet et lecture des matchs affichés...";
  try{
    const r=await fetch("/api/scrape",{method:"POST"}),data=await r.json();
    if(!r.ok)throw new Error(data.detail||"Erreur de récupération");
    allMatches=data.matches||[];combo=data.combo;render();$("#notice").textContent=data.message;toast(data.message);
    await load();
  }catch(e){$("#notice").textContent="Connexion impossible pour le moment. Les derniers matchs restent affichés.";toast("Réessaie dans un instant.")}
  finally{b.disabled=false;b.innerHTML="<span>↻</span> Actualiser les matchs"}
});
$("#searchInput").addEventListener("input",render);
$("#filter").addEventListener("change",render);
load();
setInterval(load,120000);
