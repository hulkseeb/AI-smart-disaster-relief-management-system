const allocContent = renderLayout('Smart Allocation Optimizer');
allocContent.innerHTML = `
  <section class="card allocation-toolbar">
    <div class="allocation-fields">
      <label>Disaster<select id="alDisaster"></select></label>
      <label>Critical-zone minimum coverage
        <div class="allocation-min"><input id="alMinimum" type="number" min="10" max="100" step="5" value="60"><span>%</span></div>
        <small>Default 60%. A shortage is reported if available stock cannot meet it.</small>
      </label>
      <div class="allocation-run"><button id="alGenerate">Generate four plans</button></div>
    </div>
    <p class="allocation-note">The optimizer uses the latest seven-day Phase 1 forecast. Critical zones are planned against the forecast upper bound; other zones use expected demand. Inventory is not deducted until the LP plan is approved.</p>
  </section>
  <div id="alMessage" class="fc-message" aria-live="polite"></div>
  <section class="cards fc-stats" id="alStats"></section>
  <section class="card" style="margin-bottom:16px">
    <div class="fc-heading"><div><h3 style="margin:0">Method comparison</h3><small id="alPeriod" class="muted">Select a disaster and generate plans.</small></div><button class="btn-ghost btn-sm" id="alRefresh">Refresh</button></div>
    <div class="table-wrap"><table id="alComparison"><tbody><tr><td>Loading plans…</td></tr></tbody></table></div>
  </section>
  <section class="card">
    <div class="fc-heading"><div><h3 style="margin:0">Allocation plans</h3><small class="muted">Review recommended shipments and explanations before approval.</small></div></div>
    <div id="alPlans" class="allocation-plans"><p class="muted">No plans loaded.</p></div>
  </section>`;

const $al = id => document.getElementById(id);
let allocationData = { disasters: [], plans: [] };
const escAl = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const numAl = (value, digits=1) => Number(value || 0).toLocaleString(undefined,{maximumFractionDigits:digits});
const methodName = m => ({lp:'LP Optimizer',greedy:'Greedy',equal_split:'Equal Split',nearest_first:'Nearest First'}[m] || m);
function alMessage(message, kind='') { $al('alMessage').textContent=message; $al('alMessage').className='fc-message '+kind; }
function metricCard(label,value,sub='') { return `<article class="card"><small class="muted">${label}</small><h2 class="fc-stat-value">${value}</h2><small class="muted">${sub}</small></article>`; }
function renderAlStats(plans) {
  const lp=plans.find(p=>p.Method==='lp');
  if(!lp){$al('alStats').innerHTML=metricCard('Allocation status','Not generated','Run the optimizer after generating forecasts');return;}
  $al('alStats').innerHTML=[
    metricCard('LP demand coverage',`${numAl(lp.Coverage_Pct)}%`,'Seven-day forecast need'),
    metricCard('Critical-zone coverage',`${numAl(lp.Critical_Coverage_Pct)}%`,'Average coverage of critical zone/resource pairs'),
    metricCard('Allocated quantity',numAl(lp.Allocated_Units,0),`${numAl(lp.Demand_Units,0)} units of demand`),
    metricCard('Transport effort',numAl(lp.Transport_Unit_Km,0),'Quantity × estimated km')
  ].join('');
}
function renderComparison(plans) {
  if(!plans.length){$al('alComparison').innerHTML='<tbody><tr><td>No allocation plans for this disaster.</td></tr></tbody>';return;}
  const order=['lp','greedy','equal_split','nearest_first'];
  const rows=order.map(m=>plans.find(p=>p.Method===m)).filter(Boolean);
  $al('alComparison').innerHTML=`<thead><tr><th>Method</th><th>Coverage</th><th>Critical coverage</th><th>Lowest zone</th><th>Transport effort</th><th>Plan status</th></tr></thead><tbody>${rows.map(p=>`<tr class="${p.Method==='lp'?'allocation-best':''}"><td><b>${methodName(p.Method)}</b>${p.Method==='lp'?' · recommended':''}</td><td>${numAl(p.Coverage_Pct)}%</td><td>${numAl(p.Critical_Coverage_Pct)}%</td><td>${numAl(p.Lowest_Zone_Coverage_Pct)}%</td><td>${numAl(p.Transport_Unit_Km,0)}</td><td><span class="allocation-status ${escAl(p.Status)}">${escAl(p.Status)}</span></td></tr>`).join('')}</tbody>`;
}
function renderPlanCards(plans) {
  if(!plans.length){$al('alPlans').innerHTML='<p class="muted">No plans available. Generate a seven-day forecast first, then run the optimizer.</p>';return;}
  const order=['lp','greedy','equal_split','nearest_first'];
  const sorted=order.map(m=>plans.find(p=>p.Method===m)).filter(Boolean);
  $al('alPlans').innerHTML=sorted.map(p=>{
    const isLP=p.Method==='lp';
    const canManage=['Admin','Coordinator'].includes(user?.Role);
    const lines=p.Lines||[];
    return `<article class="allocation-plan">
      <div class="allocation-plan-head"><div><h4>${methodName(p.Method)} ${isLP?'<span class="allocation-tag">Primary recommendation</span>':''}</h4><small class="muted">Plan #${p.Plan_ID} · ${new Date(p.Created_At).toLocaleString()}</small></div><span class="allocation-status ${escAl(p.Status)}">${escAl(p.Status)}</span></div>
      <div class="allocation-mini-stats"><span><b>${numAl(p.Coverage_Pct)}%</b><small>coverage</small></span><span><b>${numAl(p.Critical_Coverage_Pct)}%</b><small>critical coverage</small></span><span><b>${numAl(p.Total_Cost,0)}</b><small>estimated value</small></span><span><b>${lines.length}</b><small>shipment lines</small></span></div>
      <details><summary>Review ${lines.length} proposed shipment lines</summary>
        <div class="table-wrap"><table><thead><tr><th>Source</th><th>Destination</th><th>Resource</th><th>Quantity</th><th>Distance</th><th>Explanation</th></tr></thead><tbody>${lines.map(l=>`<tr><td>${escAl(l.Organization_Name||l.From_Inventory_ID||'—')}</td><td>${escAl(l.Zone_Name)} (${escAl(l.To_Zone_ID)})</td><td>${escAl(l.Resource_Name)}</td><td>${numAl(l.Quantity,0)} ${escAl(l.Unit||'')}</td><td>${numAl(l.Distance_Km)} km</td><td class="allocation-explanation">${escAl(l.Explanation)}</td></tr>`).join('')}</tbody></table></div>
      </details>
      <p class="allocation-notes">${escAl(p.Notes||'')}</p>
      ${p.Status==='Draft'&&canManage?`<div class="actions"><button class="btn-ghost btn-sm" data-reject="${p.Plan_ID}">Reject plan</button>${isLP?`<button class="btn-sm" data-approve="${p.Plan_ID}" ${lines.length===0?"disabled":""}>Approve and dispatch LP plan</button>`:''}</div>`:''}
    </article>`;
  }).join('');
}
async function loadAllocation() {
  const overview=await api('/allocation');
  allocationData.disasters=overview.disasters||[];
  const current=$al('alDisaster').value;
  $al('alDisaster').innerHTML=allocationData.disasters.map(d=>`<option value="${escAl(d.Disaster_ID)}">${escAl(d.Disaster_Name)} (${escAl(d.Disaster_ID)})</option>`).join('');
  if(current && allocationData.disasters.some(d=>d.Disaster_ID===current)) $al('alDisaster').value=current;
  await loadPlans();
}
async function loadPlans() {
  const did=$al('alDisaster').value;
  if(!did){allocationData.plans=[];renderAlStats([]);renderComparison([]);renderPlanCards([]);return;}
  const data=await api('/allocation/plans?disaster_id='+encodeURIComponent(did));
  allocationData.plans=data.plans||[];
  const lp=allocationData.plans.find(p=>p.Method==='lp');
  $al('alPeriod').textContent=lp?.Notes||'Generate plans to compare the four allocation methods.';
  renderAlStats(allocationData.plans);renderComparison(allocationData.plans);renderPlanCards(allocationData.plans);
}
$al('alGenerate').addEventListener('click',async()=>{
  const b=$al('alGenerate'); const minimum=Number($al('alMinimum').value);
  if(!Number.isFinite(minimum)||minimum<10||minimum>100){alMessage('Enter a critical-zone minimum between 10% and 100%.','error');return;}
  b.disabled=true;b.textContent='Optimizing…';alMessage('Preparing seven-day demand, stock, distances and zone priorities…');
  try{
    const result=await api('/allocation/generate',{method:'POST',body:{disaster_id:$al('alDisaster').value,min_critical_coverage:minimum/100}});
    alMessage(`Created ${result.plans.length} draft plans. LP optimizer and three baselines are ready for review.`,'success');
    await loadPlans();
  }catch(e){alMessage(e.message,'error');}
  finally{b.disabled=false;b.textContent='Generate four plans';}
});
$al('alDisaster').addEventListener('change',()=>loadPlans().catch(e=>alMessage(e.message,'error')));
$al('alRefresh').addEventListener('click',()=>loadPlans().then(()=>alMessage('Plans refreshed.','success')).catch(e=>alMessage(e.message,'error')));
$al('alPlans').addEventListener('click',async e=>{
  const approve=e.target.closest('[data-approve]'); const reject=e.target.closest('[data-reject]');
  if(approve){
    const id=approve.dataset.approve;
    if(!confirm('Approve this LP plan? This will create In Transit delivery records, deduct stock and append delivery-ledger entries.'))return;
    approve.disabled=true;alMessage('Approving plan and dispatching allocations…');
    try{const r=await api(`/allocation/plans/${id}/approve`,{method:'POST',body:{}});alMessage(`${r.Message} (${r.Dispatched_Lines} lines).`,'success');await loadPlans();}
    catch(err){alMessage(err.message,'error');approve.disabled=false;}
  }
  if(reject){
    const id=reject.dataset.reject;
    if(!confirm('Reject this draft plan? No inventory will be deducted.'))return;
    reject.disabled=true;
    try{await api(`/allocation/plans/${id}/reject`,{method:'POST',body:{}});alMessage(`Plan #${id} rejected.`, 'success');await loadPlans();}
    catch(err){alMessage(err.message,'error');reject.disabled=false;}
  }
});
loadAllocation().catch(e=>alMessage(e.message,'error'));
