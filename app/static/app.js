const $ = (s) => document.querySelector(s);
let allMatches = [];
let lastCombo = null;

const today = new Intl.DateTimeFormat("fr-FR", {
  weekday: "long", day: "numeric", month: "long", year: "numeric",
  timeZone: "Africa/Kinshasa"
}).format(new Date());
$("#today").textContent = today;
$("#matchList").insertAdjacentHTML("beforebegin", '<section id="combo"></section>');
$("#filter").insertAdjacentHTML("afterend", '<select id="sortSel"><option value="time">Par heure</option><option value="prob">Par probabilité</option></select>');

function esc(v){return String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))}
function toast(message){const t=$("#toast");t.textContent=message;t.classList.add("show");setTimeout(()=>t.classList.remove("show"),3500)}
function setInfo(message){$("#analyzeInfo").textContent=message}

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
    ${unavailable?`<p>${esc(group.note||"Données non disponibles.")}</p>`:`<div class="prediction-picks">${group.picks.map(p=>`<div class="prediction-pick"><div><b>${esc(p.selection)}</b><small>${esc(p.market||group.title)}${p.reason?` · ${esc(p.reason)}`:""}</small></div><strong>${Number(p.probability).toFixed(1)}%</strong></div>`).join("")}</div>${group.note?`<small class="group-note">${esc(group.note)}</small>`:""}`}
  </section>`;
}

function render(){
  const q=$("#searchInput").value.trim().toLowerCase();
  const filter=$("#filter").value;
  const sort=$("#sortSel").value;
  const rows=allMatches.filter(m=>(!q||`${m.home} ${m.away} ${m.competition}`.toLowerCase().includes(q))&&(filter!=="pick"||m.best_pick))
    .sort((a,b)=>sort==="prob"?(b.best_pick?.probability??-1)-(a.best_pick?.probability??-1):(a.kickoff||"").localeCompare(b.kickoff||""));
  $("#matchCount").textContent=allMatches.length||"0";
  $("#pickCount").textContent=allMatches.filter(m=>m.best_pick).length;
  if(!rows.length){
    $("#matchList").innerHTML=`<div class="empty">${allMatches.length?"Aucun match ne correspond à ta recherche.":"Aucun match disponible. Vérifie la clé PitchAPI puis relance la récupération."}</div>`;
    return;
  }
  $("#matchList").innerHTML=rows.map(m=>{
    const best=m.best_pick;
    const formText=(f)=>f?`${f.wins}V ${f.draws}N ${f.losses}D · ${f.scored} buts marqués et ${f.conceded} encaissés / match (${f.n} matchs)`:"Forme indisponible";
    return `<article class="match-card">
      <div class="match-meta"><span>${esc(m.competition||"Football")}</span><span>${esc(m.kickoff||"Horaire non disponible")}</span></div>
      <div class="teams"><span>${esc(m.home)}</span><span class="vs">VS</span><span>${esc(m.away)}</span></div>
      ${renderProbBar(m.result_probabilities)}
      ${best?`<div class="pick"><div><div class="pick-label">PRONOSTIC GLOBAL LE PLUS PROBABLE</div><div class="pick-name">${esc(best.selection)}</div><div class="pick-sub">${esc(best.market)} · ${Number(best.probability).toFixed(1)}% estimés</div></div><div><div class="odd">${Number(best.probability).toFixed(1)}%</div><div class="conf conf-ok">Modèle statistique</div></div></div>`:`<div class="pick"><div><div class="pick-label">ANALYSE INDISPONIBLE</div><div class="pick-name">${esc(m.data_error||"Statistiques insuffisantes")}</div></div></div>`}
      <div class="form-summary"><b>Forme récente</b><p><strong>${esc(m.home)}</strong> : ${esc(formText(m.home_form))}</p><p><strong>${esc(m.away)}</strong> : ${esc(formText(m.away_form))}</p><small>Buts attendus : ${m.expected_goals?`${m.expected_goals.home} – ${m.expected_goals.away}`:"non calculés"} · qualité des données : ${esc(m.quality||"non évaluée")}</small></div>
      <details class="market-details"><summary>Voir tous les marchés du catalogue (1 à 12)</summary>
        ${(m.groups||[]).map(renderGroup).join("")}
      </details>
      <small class="data-warning">${esc(m.warning||"Les probabilités sont estimatives.")}</small>
      ${m.market_coverage?`<small class="data-warning">Marchés couverts : ${m.market_coverage.available_groups}/${m.market_coverage.total_groups} catégories selon les données disponibles.</small>`:""}
    </article>`;
  }).join("");
}

async function loadDaily(force=false){
  const button=$("#refreshBtn");
  button.disabled=true;button.textContent="Récupération des données…";
  setInfo("Connexion à PitchAPI et récupération des rencontres du jour…");
  try{
    const response=await fetch(force?"/api/daily/refresh":"/api/daily",{method:force?"POST":"GET"});
    const data=await response.json();
    if(!response.ok) throw new Error(data.detail||"Erreur lors de la récupération PitchAPI.");
    allMatches=data.matches||[];
    lastCombo=data.combo||null;
    render();
    const time=new Date(data.updated_at||Date.now()).toLocaleTimeString("fr-FR",{hour:"2-digit",minute:"2-digit",timeZone:"Africa/Kinshasa"});
    $("#lastUpdate").textContent=time;
    $("#runStatus").textContent=`Source PitchAPI · ${data.date||"aujourd'hui"}`;
    $("#notice").textContent=`${data.matches?.length||0} rencontre(s) récupérée(s) automatiquement depuis PitchAPI. Les marchés non couverts par les données réelles sont signalés comme indisponibles.`;
    setInfo(`${allMatches.length} match(s) chargés. Les pronostics sont calculés à partir de la forme récente, sans copier Winner.bet.`);
    if(force) toast(`${allMatches.length} match(s) analysé(s).`);
  }catch(error){
    setInfo(error.message||"Impossible de récupérer les matchs.");
    $("#notice").textContent=error.message||"Erreur PitchAPI.";
    toast(error.message||"Erreur PitchAPI.");
  }finally{
    button.disabled=false;button.textContent="Actualiser les matchs et les analyses";
  }
}

$("#refreshBtn").addEventListener("click",()=>loadDaily(true));
$("#searchInput").addEventListener("input",render);
$("#filter").addEventListener("change",render);
$("#sortSel").addEventListener("change",render);
loadDaily(false);
