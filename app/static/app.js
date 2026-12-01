const $ = (s) => document.querySelector(s);
let allMatches = [];
let lastCombo = null;
let isLoading = false;

const today = new Intl.DateTimeFormat("fr-FR", {
  weekday: "long", day: "numeric", month: "long", year: "numeric",
  timeZone: "Africa/Kinshasa"
}).format(new Date());
$("#today").textContent = today;

function esc(v){return String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))}
function toast(message){const t=$("#toast");t.textContent=message;t.classList.add("show");setTimeout(()=>t.classList.remove("show"),3500)}
function setInfo(message){const n=$("#notice"); if(n)n.textContent=message}

function renderProbBar(probabilities){
  if(!probabilities) return "";
  const p=probabilities;
  return `<div class="pbar"><span class="h" style="width:${p.home}%"></span><span class="d" style="width:${p.draw}%"></span><span class="a" style="width:${p.away}%"></span></div>
    <div class="plabels"><span>1 · ${p.home}%</span><span>X · ${p.draw}%</span><span>2 · ${p.away}%</span></div>`;
}
function renderGroup(group){
  const unavailable=group.status!=="available" || !group.picks?.length;
  return `<section class="prediction-group ${unavailable?"is-unavailable":""}">
    <div class="prediction-group-head"><b>${group.number}. ${esc(group.title)}</b><span>${unavailable?"Données insuffisantes":"Analyse disponible"}</span></div>
    ${unavailable?`<p>${esc(group.note||"Données non disponibles pour ce marché.")}</p>`:`<div class="prediction-picks">${group.picks.map(p=>`<div class="prediction-pick"><div><b>${esc(p.selection)}</b><small>${esc(p.market||group.title)}${p.reason?` · ${esc(p.reason)}`:""}</small></div><strong>${Number(p.probability).toFixed(1)}%</strong></div>`).join("")}</div>${group.note?`<small class="group-note">${esc(group.note)}</small>`:""}`}
  </section>`;
}
function renderCombo(combo){
  const el=$("#combo");
  if(!combo?.legs?.length){el.innerHTML="";return;}
  el.innerHTML=`<section class="combo"><div class="eyebrow">SÉLECTION MULTIPLE · INDICATIVE</div><h2>Combinaison proposée</h2>${combo.legs.map(l=>`<div class="leg"><span>${esc(l.match)}<small>${esc(l.market)} · ${esc(l.selection)}</small></span><b>${Number(l.odds||0).toFixed(2)}</b></div>`).join("")}<div class="leg total"><span>Cote totale estimée</span><b>${Number(combo.total_odds||0).toFixed(2)}</b></div><small>${esc(combo.warning||"Une combinaison augmente le risque.")}</small></section>`;
}
function render(){
  const q=$("#searchInput").value.trim().toLowerCase();
  const filter=$("#filter").value;
  const sort=$("#sortSel").value;
  const rows=allMatches.filter(m=>(!q||`${m.home} ${m.away} ${m.competition}`.toLowerCase().includes(q))&&(filter!=="pick"||m.best_pick))
    .sort((a,b)=>sort==="prob"?(b.best_pick?.probability??-1)-(a.best_pick?.probability??-1):(a.kickoff||"").localeCompare(b.kickoff||""));
  $("#matchCount").textContent=allMatches.length;
  $("#pickCount").textContent=allMatches.filter(m=>m.best_pick).length;
  renderCombo(lastCombo);
  if(!rows.length){
    $("#matchList").innerHTML=`<div class="empty">${allMatches.length?"Aucun match ne correspond à ta recherche.":"Aucun match n'a été retourné. Vérifie la connexion PitchAPI et les journaux du serveur."}</div>`;
    return;
  }
  $("#matchList").innerHTML=rows.map(m=>{
    const best=m.best_pick;
    const formText=(f)=>f?`${f.wins??"—"}V ${f.draws??"—"}N ${f.losses??"—"}D · ${f.scored??"—"} buts marqués et ${f.conceded??"—"} encaissés / match (${f.n??0} matchs)`:"Forme indisponible";
    return `<article class="match-card">
      <div class="match-meta"><span>${esc(m.competition||"Football")}</span><span>${esc(m.kickoff||"Horaire non disponible")}</span></div>
      <div class="teams"><span>${esc(m.home)}</span><span class="vs">VS</span><span>${esc(m.away)}</span></div>
      ${renderProbBar(m.result_probabilities)}
      ${best?`<div class="pick"><div><div class="pick-label">MEILLEUR PRONOSTIC ESTIMÉ</div><div class="pick-name">${esc(best.selection)}</div><div class="pick-sub">${esc(best.market)} · ${Number(best.probability).toFixed(1)}% estimés</div></div><div><div class="odd">${Number(best.probability).toFixed(1)}%</div><div class="conf conf-ok">${esc(best.risk||"Modèle statistique")}</div></div></div>`:`<div class="pick"><div><div class="pick-label">ANALYSE INDISPONIBLE</div><div class="pick-name">${esc(m.data_error||"Statistiques insuffisantes")}</div></div></div>`}
      <div class="form-summary"><b>Forme récente · PitchAPI</b><p><strong>${esc(m.home)}</strong> : ${esc(formText(m.home_form))}</p><p><strong>${esc(m.away)}</strong> : ${esc(formText(m.away_form))}</p><small>Buts attendus : ${m.expected_goals?`${m.expected_goals.home} – ${m.expected_goals.away}`:"non calculés"} · qualité des données : ${esc(m.quality||"non évaluée")}</small></div>
      <details class="market-details"><summary>Voir les marchés analysés (catégories 1 à 12)</summary>${(m.groups||[]).map(renderGroup).join("")}</details>
      <small class="data-warning">${esc(m.warning||"Probabilités estimatives, non garanties.")}</small>
      ${m.market_coverage?`<small class="data-warning">Marchés couverts : ${m.market_coverage.available_groups}/${m.market_coverage.total_groups} catégories selon les données disponibles.</small>`:""}
    </article>`;
  }).join("");
}

async function loadDaily(force=false){
  if(isLoading)return;
  const button=$("#refreshBtn");
  isLoading=true;
  button.disabled=true;
  button.textContent="Chargement…";
  setInfo("Connexion au serveur et récupération des matchs du jour depuis PitchAPI…");
  try{
    const response=await fetch(force?"/api/daily/refresh":"/api/daily",{
      method:force?"POST":"GET",
      headers:{"Accept":"application/json"}
    });
    let data={};
    try{data=await response.json()}catch(_){}
    if(!response.ok) throw new Error(data.detail||data.error||`Erreur serveur (${response.status}).`);
    if(!Array.isArray(data.matches)) throw new Error("Réponse serveur invalide : la liste des matchs est absente.");
    allMatches=data.matches;
    lastCombo=data.combo||null;
    render();
    const time=new Date(data.updated_at||Date.now()).toLocaleTimeString("fr-FR",{hour:"2-digit",minute:"2-digit",timeZone:"Africa/Kinshasa"});
    $("#lastUpdate").textContent=time;
    $("#runStatus").textContent=`Source PitchAPI · ${data.date||"aujourd'hui"}`;
    setInfo(`${allMatches.length} rencontre(s) chargée(s) automatiquement depuis PitchAPI. Aucun copier-coller Winner.bet n'est nécessaire.`);
    if(force)toast(`${allMatches.length} match(s) actualisé(s).`);
  }catch(error){
    setInfo(error.message||"Impossible de récupérer les matchs.");
    $("#lastUpdate").textContent="Échec";
    $("#runStatus").textContent="Vérifier le serveur";
    $("#matchList").innerHTML=`<div class="empty error-state"><b>Impossible de charger les matchs.</b><br>${esc(error.message)}<br><small>Vérifie que le backend expose GET /api/daily et POST /api/daily/refresh et que la clé PITCHAPI_API_KEY est configurée côté serveur.</small></div>`;
    if(force)toast(error.message||"Erreur de récupération.");
  }finally{
    isLoading=false;
    button.disabled=false;
    button.textContent="↻ Actualiser";
  }
}

$("#refreshBtn").addEventListener("click",()=>loadDaily(true));
$("#searchInput").addEventListener("input",render);
$("#filter").addEventListener("change",render);
$("#sortSel").addEventListener("change",render);
loadDaily(false);
setInterval(()=>loadDaily(false),30*60*1000);
