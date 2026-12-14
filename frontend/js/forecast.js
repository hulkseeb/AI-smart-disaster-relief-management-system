const content = renderLayout('Demand Forecaster');
content.innerHTML = `
  <section class="forecast-toolbar card">
    <label>Disaster<select id="fcDisaster"></select></label>
    <label>Zone<select id="fcZone"></select></label>
    <label>Resource<select id="fcResource"></select></label>
    <label>Forecast horizon<select id="fcHorizon">
      <option value="3">3 days</option><option value="5">5 days</option><option value="7" selected>7 days</option>
    </select></label>
    <label style="display:flex;align-items:center;gap:8px"><input id="fcUseWeather" type="checkbox" style="width:auto"> Use weather rainfall</label>
    <button id="fcRun">Generate forecast</button>
  </section>
  <div id="fcMessage" class="fc-message" aria-live="polite"></div>
  <section class="cards fc-stats" id="fcStats"></section>
  <section class="card fc-chart-card">
    <div class="fc-heading"><div><h3>Predicted demand vs Sphere baseline</h3>
      <p class="note" id="fcSubtitle">Select a disaster, zone and resource.</p></div>
    </div>
    <div class="chartbox fc-chartbox"><canvas id="fcChart"></canvas></div>
    <p class="note">The shaded band is the model's 10th–90th percentile quantile estimate. Historical actual demand is shown when available.</p>
  </section>
  <section class="card fc-table-card">
    <h3>Forecast records</h3>
    <div class="table-scroll"><table id="fcTable"></table></div>
  </section>
  <section class="card fc-table-card">
    <h3>Model explainability</h3><p class="note" id="fcExplainNote">Feature importance shows which inputs the trained tree model relies on most; it does not imply causation.</p>
    <button id="fcExplain">Load feature importance</button><div class="chartbox" style="margin-top:12px"><canvas id="fcImportanceChart"></canvas></div>
  </section>
  <section class="card fc-table-card">
    <h3>What-if demand simulation</h3><p class="note">Test changes to affected people, displaced people and rainfall. This simulation does not modify saved forecasts or operational records.</p>
    <div class="forecast-toolbar"><label>Affected people change (%)<input id="wiAffected" type="number" value="0" min="-90" max="300"></label>
    <label>Displaced people change (%)<input id="wiDisplaced" type="number" value="0" min="-90" max="300"></label>
    <label>Rainfall change (mm)<input id="wiRain" type="number" value="0" min="-500" max="1000"></label>
    <button id="wiRun">Run what-if</button></div><p id="wiMessage" class="note" aria-live="polite"></p><div class="table-scroll"><table id="wiTable"></table></div>
  </section>
  <section class="card fc-table-card">
    <h3>Weather outlook</h3><p class="note">Seven-day Open-Meteo precipitation and temperature outlook for zones with coordinates. External weather data is contextual input, not measured river level.</p>
    <button id="fcWeather">Load weather outlook</button><div id="fcWeatherResults" class="table-scroll"></div>
  </section>
  <section class="card fc-table-card"><h3>Open forecast spike alerts</h3><button id="fcAlerts">Refresh alerts</button><div id="fcAlertResults"></div></section>
  <section class="card fc-table-card">
    <h3>Model evaluation runs</h3>
    <p class="note">Evaluation uses held-out disaster scenarios, not randomly selected daily rows.</p>
    <div class="table-scroll"><table id="fcRuns"></table></div>
  </section>
`;

const $fc = id => document.getElementById(id);
let fcChart = null;
let currentData = null;

function optionList(items, valueKey, labelFn, selected) {
  return items.map(item => `<option value="${item[valueKey]}" ${item[valueKey] === selected ? 'selected' : ''}>${labelFn(item)}</option>`).join('');
}
function fmt(value, digits=2) {
  if (value === null || value === undefined || value === '') return '—';
  return Number(value).toLocaleString(undefined, {maximumFractionDigits: digits});
}
function setMessage(message, type='info') {
  const node = $fc('fcMessage');
  node.textContent = message || '';
  node.className = `fc-message ${type}`;
}
function renderStats(data) {
  const rows = data.forecasts || [];
  const future = rows.filter(r => r.Actual_Qty === null);
  const avgPred = future.length ? future.reduce((s,r)=>s+Number(r.Predicted_Qty||0),0)/future.length : 0;
  const avgBase = future.length ? future.reduce((s,r)=>s+Number(r.Baseline_Qty||0),0)/future.length : 0;
  const version = future.find(r=>r.Model_Version && r.Model_Version !== 'baseline-v0')?.Model_Version || 'Not trained / baseline only';
  $fc('fcStats').innerHTML = [
    ['Forecast records', future.length],
    ['Average predicted quantity', fmt(avgPred)],
    ['Average Sphere baseline', fmt(avgBase)],
    ['Model version', version]
  ].map(([label,value])=>`<div class="card stat"><span>${label}</span><b class="fc-stat-value">${value}</b></div>`).join('');
}
function renderChart(rows) {
  const labels = rows.map(r => new Date(r.Forecast_Date).toLocaleDateString(undefined,{month:'short',day:'numeric'}));
  if (fcChart) fcChart.destroy();
  const hasBand = rows.some(r => r.Lower_Bound !== null && r.Upper_Bound !== null);
  const datasets = [];
  if (hasBand) {
    datasets.push({
      label:'Lower bound', data:rows.map(r=>r.Lower_Bound===null?null:Number(r.Lower_Bound)),
      borderColor:'transparent', backgroundColor:'transparent', pointRadius:0, borderWidth:0
    });
    datasets.push({
      label:'10th–90th percentile band', data:rows.map(r=>r.Upper_Bound===null?null:Number(r.Upper_Bound)),
      borderColor:'transparent', backgroundColor:'rgba(255,122,26,.15)', pointRadius:0, borderWidth:0,
      fill:'-1'
    });
  }
  datasets.push({
    label:'Predicted demand', data:rows.map(r=>Number(r.Predicted_Qty)),
    borderColor:'#2563eb', backgroundColor:'#2563eb', tension:.25, pointRadius:3
  });
  datasets.push({
    label:'Sphere baseline', data:rows.map(r=>Number(r.Baseline_Qty)),
    borderColor:'#f59e0b', backgroundColor:'#f59e0b', borderDash:[6,4],
    tension:.2, pointRadius:2
  });
  if (rows.some(r=>r.Actual_Qty!==null)) {
    datasets.push({
      label:'Actual demand', data:rows.map(r=>r.Actual_Qty===null?null:Number(r.Actual_Qty)),
      borderColor:'#16a34a', backgroundColor:'#16a34a', tension:.2, pointRadius:3
    });
  }
  fcChart = new Chart($fc('fcChart'), {
    type:'line', data:{labels,datasets},
    options:{
      responsive:true, maintainAspectRatio:false,
      interaction:{mode:'index',intersect:false},
      plugins:{legend:{position:'bottom'}},
      scales:{
        x:{grid:{display:false}},
        y:{beginAtZero:true,title:{display:true,text:rows[0]?.Unit ? `Quantity (${rows[0].Unit})` : 'Quantity'}}
      }
    }
  });
}
function renderTable(rows) {
  $fc('fcTable').innerHTML = `<thead><tr>
    <th>Date</th><th>Model</th><th>Baseline</th><th>Predicted</th><th>Lower</th><th>Upper</th><th>Actual</th>
  </tr></thead><tbody>${rows.map(r=>`<tr>
    <td>${new Date(r.Forecast_Date).toLocaleDateString()}</td>
    <td>${r.Model_Version || '—'}</td><td>${fmt(r.Baseline_Qty)}</td>
    <td><b>${fmt(r.Predicted_Qty)}</b></td><td>${fmt(r.Lower_Bound)}</td>
    <td>${fmt(r.Upper_Bound)}</td><td>${fmt(r.Actual_Qty)}</td>
  </tr>`).join('')}</tbody>`;
}
function renderRuns(runs) {
  if (!runs.length) {
    $fc('fcRuns').innerHTML = '<tbody><tr><td>No model runs yet. Train the model from the backend first.</td></tr></tbody>';
    return;
  }
  $fc('fcRuns').innerHTML = `<thead><tr>
    <th>Trained</th><th>Version</th><th>Train rows</th><th>Test rows</th>
    <th>Model MAE</th><th>Sphere MAE</th><th>RMSE</th><th>Interval coverage</th>
  </tr></thead><tbody>${runs.map(r=>`<tr>
    <td>${new Date(r.Trained_At).toLocaleString()}</td><td>${r.Version}</td>
    <td>${fmt(r.Train_Rows,0)}</td><td>${fmt(r.Test_Rows,0)}</td>
    <td>${fmt(r.MAE)}</td><td>${fmt(r.Baseline_MAE)}</td>
    <td>${fmt(r.RMSE)}</td><td>${r.Coverage_Pct===null?'—':fmt(r.Coverage_Pct)+'%'}</td>
  </tr>`).join('')}</tbody>`;
}
async function loadForecast() {
  const params = new URLSearchParams();
  if ($fc('fcDisaster').value) params.set('disaster_id',$fc('fcDisaster').value);
  if ($fc('fcZone').value) params.set('zone_id',$fc('fcZone').value);
  if ($fc('fcResource').value) params.set('resource_id',$fc('fcResource').value);
  const data = await api('/forecast?' + params.toString());
  currentData = data;

  $fc('fcDisaster').innerHTML = optionList(data.disasters,'Disaster_ID',d=>`${d.Disaster_Name} (${d.Disaster_ID})`,data.selected_disaster);
  $fc('fcZone').innerHTML = optionList(data.zones,'Zone_ID',z=>`${z.Zone_Name} (${z.Zone_ID})`,data.selected_zone);
  $fc('fcResource').innerHTML = optionList(data.resources,'Resource_ID',r=>`${r.Resource_Name} (${r.Unit})`,data.selected_resource);

  const rows = data.forecasts || [];
  const selectedZone = data.zones.find(z=>z.Zone_ID===data.selected_zone);
  const selectedResource = data.resources.find(r=>r.Resource_ID===data.selected_resource);
  $fc('fcSubtitle').textContent = `${selectedZone?.Zone_Name || 'No zone'} · ${selectedResource?.Resource_Name || 'No resource'} · ${data.selected_disaster || ''}`;
  renderStats(data);
  renderChart(rows);
  renderTable(rows);
  renderRuns(data.runs || []);
}
$fc('fcDisaster').addEventListener('change', async()=>{ $fc('fcZone').value=''; await loadForecast(); });
$fc('fcZone').addEventListener('change',()=>loadForecast().catch(e=>setMessage(e.message,'error')));
$fc('fcResource').addEventListener('change',()=>loadForecast().catch(e=>setMessage(e.message,'error')));
$fc('fcRun').addEventListener('click', async()=>{
  const button=$fc('fcRun');
  button.disabled=true; button.textContent='Generating…';
  setMessage('Generating forecasts from the latest recorded zone conditions…');
  try {
    const result=await api('/forecast/run',{method:'POST',body:{
      disaster_id:$fc('fcDisaster').value,
      horizon_days:Number($fc('fcHorizon').value),
      use_weather:$fc('fcUseWeather').checked
    }});
    setMessage(`Generated ${result.forecast_rows} predictions for ${result.zones} zones. Updated ${result.updated_rows} existing rows and inserted ${result.inserted_rows} new rows. Created ${result.spike_alerts_created || 0} forecast-spike alerts. ${result.weather_integrated ? `Weather rainfall integrated for ${result.weather_zones} zones.` : (result.weather_integrated===false && $fc('fcUseWeather').checked ? 'Weather data was not integrated.' : '')}`, 'success');
    await loadForecast();
  } catch(e) {
    setMessage(e.message,'error');
  } finally {
    button.disabled=false; button.textContent='Generate forecast';
  }
});
loadForecast().catch(e=>setMessage(e.message,'error'));

// Phase 4: explainability, non-persistent what-if simulations, weather context and AI alerts.
let fcImportanceChart=null;
$fc('fcExplain').addEventListener('click',async()=>{try{const d=await api('/ai/explainability');$fc('fcExplainNote').textContent=`${d.model||'Model'} · ${d.version||''}. ${d.method||d.message||''}`;if(fcImportanceChart)fcImportanceChart.destroy();fcImportanceChart=new Chart($fc('fcImportanceChart'),{type:'bar',data:{labels:(d.features||[]).map(x=>x.feature),datasets:[{label:'Relative importance',data:(d.features||[]).map(x=>x.importance)}]},options:{indexAxis:'y',responsive:true,maintainAspectRatio:false,plugins:{legend:{display:false}}}});}catch(e){$fc('fcExplainNote').textContent=e.message;}});
$fc('wiRun').addEventListener('click',async()=>{const node=$fc('wiMessage');node.textContent='Running simulation…';try{const d=await api('/ai/what-if',{method:'POST',body:{disaster_id:$fc('fcDisaster').value,horizon_days:Number($fc('fcHorizon').value),affected_change_pct:Number($fc('wiAffected').value),displaced_change_pct:Number($fc('wiDisplaced').value),rainfall_change_mm:Number($fc('wiRain').value)}});const rows=d.rows||[];const chosen=rows.filter(x=>x.Zone_ID===$fc('fcZone').value&&x.Resource_ID===$fc('fcResource').value);$fc('wiTable').innerHTML=`<thead><tr><th>Date</th><th>Baseline prediction</th><th>What-if prediction</th><th>Change</th></tr></thead><tbody>${chosen.map(x=>`<tr><td>${x.Forecast_Date}</td><td>${fmt(x.Baseline_Predicted_Qty)}</td><td>${fmt(x.What_If_Predicted_Qty)}</td><td>${fmt(x.Change_Qty)}</td></tr>`).join('')||'<tr><td colspan="4">No results for the selected zone/resource.</td></tr>'}</tbody>`;node.textContent=d.warning;}catch(e){node.textContent=e.message;}});
$fc('fcWeather').addEventListener('click',async()=>{const box=$fc('fcWeatherResults');box.textContent='Loading weather…';try{const d=await api('/ai/weather?disaster_id='+encodeURIComponent($fc('fcDisaster').value));box.innerHTML=(d.zones||[]).map(z=>z.error?`<p>${z.zone_name}: ${z.error}</p>`:`<h4>${z.zone_name}</h4><table><thead><tr><th>Date</th><th>Precipitation (mm)</th><th>Min °C</th><th>Max °C</th></tr></thead><tbody>${z.dates.map((dt,i)=>`<tr><td>${dt}</td><td>${fmt(z.precipitation_mm[i])}</td><td>${fmt(z.temperature_min_c[i])}</td><td>${fmt(z.temperature_max_c[i])}</td></tr>`).join('')}</tbody></table>`).join('')||'No weather data available.';}catch(e){box.textContent=e.message;}});
$fc('fcAlerts').addEventListener('click',async()=>{const box=$fc('fcAlertResults');box.textContent='Loading alerts…';try{const d=await api('/ai/alerts');box.innerHTML=(d.alerts||[]).map(a=>`<p><b>${a.Severity}</b> · ${a.Zone_Name||a.Zone_ID} · ${a.Message} <small>${new Date(a.Created_At).toLocaleString()}</small></p>`).join('')||'<p>No open forecast spike alerts.</p>';}catch(e){box.textContent=e.message;}});
