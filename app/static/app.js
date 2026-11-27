const $ = (s) => document.querySelector(s);
let allMatches = [];
const today = new Date();
$("#today").textContent = new Intl.DateTimeFormat("fr-FR",{weekday:"long",day:"numeric",month:"long",year:"numeric"}).format(today);
function toast(message){const t=$("#toast");t.textContent=message;t.classList.add("show");setTimeout(()=>t.classList.remove("show"),3200)}
function esc(v){return String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))}
function render(){
  const q=$("#searchInput").value.trim().toLowerCase(), filter=$("#filter").value;
  const rows=allMatches.filter(m=>(!q||`${m.home} ${m.away} ${m.competition}`.toLowerCase().includes(q))&&(filter==="all"||m.best_pick));
  $("#matchCount").textContent=allMatches.length;
  $("#pickCount").textContent=allMatches.filter(m=>m.best_pick).length;
  if(!rows.length){$("#matchList").innerHTML=`<div class="empty">${allMatches.length?"Aucun match ne correspond à ta recherche.":"Aucun match enregistré. Lance une récupération depuis Winner.bet."}</div>`;return}
  $("#matchList").innerHTML=rows.map(m=>{
    const p=m.best_pick;
    return `<article class="match-card">
      <div class="match-meta"><span>${esc(m.competition||"Football")}</span><span>${esc(m.kickoff||"Horaire non détecté")}</span></div>
      <div class="teams"><span>${esc(m.home)}</span><span class="vs">VS</span><span>${esc(m.away)}</span></div>
      <div class="pick">${p?`<div><div class="pick-label">SÉLECTION CLASSÉE N°1</div><div class="pick-name">${esc(p.selection)}</div><div class="pick-sub">${esc(p.market)} · ${esc(p.probability)}% ${esc(p.probability_type)}</div></div><div class="odd">${Number(p.odds).toFixed(2)}</div>`:`<div><div class="pick-label">ANALYSE INDISPONIBLE</div><div class="pick-name">Cotes insuffisantes</div><div class="pick-sub">Marchés non détectés correctement</div></div>`}</div>
      <div class="pick-sub">${p?esc(p.note):""}</div>
    </article>`;
  }).join("");
}
async function load(){
  try{
    const r=await fetch("/api/matches"),data=await r.json();allMatches=data.matches||[];render();
    const s=await fetch("/api/status").then(x=>x.json());
    if(s.last_run){$("#lastUpdate").textContent=new Date(s.last_run.finished_at).toLocaleTimeString("fr-FR",{hour:"2-digit",minute:"2-digit"});$("#runStatus").textContent=s.last_run.status==="success"?"Récupération terminée":s.last_run.message||s.last_run.status}
  }catch(e){$("#notice").textContent="Impossible de contacter le serveur local."}
}
$("#refreshBtn").addEventListener("click",async()=>{
  const b=$("#refreshBtn");b.disabled=true;b.innerHTML="<span>◌</span> Récupération...";
  $("#notice").textContent="Ouverture de Winner.bet et lecture des matchs affichés...";
  try{
    const r=await fetch("/api/scrape",{method:"POST"}),data=await r.json();
    if(!r.ok)throw new Error(data.detail||"Erreur de récupération");
    allMatches=data.matches||[];render();$("#notice").textContent=data.message;toast(data.message);
    await load();
  }catch(e){$("#notice").textContent=e.message;toast("La récupération a échoué. Consulte le serveur.")}
  finally{b.disabled=false;b.innerHTML="<span>↻</span> Actualiser les matchs"}
});
$("#searchInput").addEventListener("input",render);
$("#filter").addEventListener("change",render);
load();
        
