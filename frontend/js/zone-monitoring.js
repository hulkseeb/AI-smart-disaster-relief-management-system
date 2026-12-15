// Feature 3: Unreached-Zone Detection and Escalation
const zmRoot = renderLayout('Unreached Zone Monitoring' + (user && user.Role === 'Coordinator' && user.Divisions ? ' · ' + user.Divisions.replaceAll(',', ', ') : ''));
zmRoot.innerHTML = `
  <section class="card" style="margin-bottom:16px">
    <div class="pm-toolbar">
      <label>Disaster<select id="zmDisaster"></select></label>
      <label>Evaluate as of <input type="datetime-local" id="zmAsOf"></label>
      <button class="btn-ghost" id="zmDataTime" type="button" title="Fill in the time of the newest delivery or report in the data">Use latest data time</button>
      <button id="zmRecalc" type="button">Recalculate coverage</button>
    </div>
    <p class="pm-note" id="zmNote">Gap score = 100 × (0.50 demand shortage + 0.25 delivery inactivity + 0.15 emergency reports + 0.10 zone risk).
      Under 30 is OK, 30 to 59 is Watch, 60 or more is Critical. Only confirmed deliveries count as covered.</p>
  </section>
  <div id="zmMessage" class="fc-message" aria-live="polite"></div>
  <section class="cards" id="zmStats"></section>
  <div class="pm-split">
    <section class="card"><h3>Zone status map</h3>
      <div class="pm-legend"><span><i style="background:#16a34a"></i>OK</span><span><i style="background:#f59e0b"></i>Watch</span><span><i style="background:#ef4444"></i>Critical</span><span>Circle size grows with the gap score</span></div>
      <div id="map"></div></section>
    <section class="card"><h3>Active alerts</h3><div class="pm-alerts" id="zmAlerts"><p class="muted">Loading…</p></div></section>
  </div>
  <section class="card" style="margin-bottom:16px">
    <div class="fc-heading"><h3 style="margin:0">All zones</h3><small class="muted" id="zmComputed"></small></div>
    <div class="table-wrap" style="overflow:auto"><table class="pm-table" id="zmTable"><tbody><tr><td>Loading…</td></tr></tbody></table></div>
  </section>
  <section class="card" id="zmDetail" hidden></section>`;

const $z = id => document.getElementById(id);
const escZ = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const money = v => v == null ? '—' : 'BDT ' + new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(v);
const pct = v => v == null ? '—' : Math.round(v * 100) + '%';
const fmtHours = h => h == null ? '—' : h >= 48 ? (h / 24).toFixed(1) + ' days' : Math.round(h) + ' h';
function zmMsg(text, kind = '') { $z('zmMessage').textContent = text; $z('zmMessage').className = 'fc-message ' + kind; }

const zmMap = initMap('map'), zmLayer = L.layerGroup().addTo(zmMap), zmMarkers = {};
let zmZones = [], zmSelected = null, zmHistoryChart = null, zmFitted = false;
const canWrite = ['Admin', 'Coordinator'].includes(user && user.Role);
if (!canWrite) $z('zmRecalc').hidden = true;

async function zmLoadDisasters() {
  const { disasters } = await api('/coverage/disasters');
  $z('zmDisaster').innerHTML = disasters.map(d => `<option value="${escZ(d.Disaster_ID)}">${escZ(d.Disaster_Name)}${d.Status === 'Ongoing' ? ' (ongoing)' : ''}</option>`).join('')
    || '<option value="">No disaster available</option>';
}

async function zmLoad(keepSelection = true) {
  const did = $z('zmDisaster').value;
  if (!did) { zmMsg('No disaster with affected zones is available to you.', 'error'); return; }
  const [cov, al] = await Promise.all([
    api('/coverage?disaster_id=' + encodeURIComponent(did)),
    api('/alerts?disaster_id=' + encodeURIComponent(did) + '&alert_type=UNREACHED_ZONE')
  ]);
  zmZones = cov.zones;
  $z('zmDataTime').dataset.time = cov.latest_activity || '';
  renderStats(cov);
  renderMap();
  renderAlerts(al.alerts);
  renderTable();
  $z('zmComputed').textContent = cov.computed_at ? 'Last calculated ' + new Date(cov.computed_at).toLocaleString() : '';
  if (!cov.zones.length) zmMsg('No coverage has been calculated for this disaster yet. Press "Recalculate coverage".', '');
  const first = cov.zones.find(z => z.Forecast_Source);
  if (first) $z('zmNote').dataset.src = first.Forecast_Source;
  if (keepSelection && zmSelected && zmZones.some(z => z.Zone_ID === zmSelected)) selectZone(zmSelected, false);
  else { zmSelected = null; $z('zmDetail').hidden = true; }
}

function renderStats(cov) {
  const s = cov.summary, n = cov.zones.length;
  const withCov = cov.zones.filter(z => z.Coverage_Ratio != null);
  const avg = withCov.length ? withCov.reduce((a, z) => a + z.Coverage_Ratio, 0) / withCov.length : null;
  $z('zmStats').innerHTML = [
    ['Zones monitored', n, '#2563eb'], ['Critical', s.Critical, '#ef4444'], ['Watch', s.Watch, '#f59e0b'],
    ['OK', s.OK, '#16a34a'], ['Average coverage', pct(avg), '#7c3aed']
  ].map(([k, v, c]) => `<div class="card stat" style="--c:${c}"><span>${k}</span><b>${v}</b></div>`).join('');
}

function renderMap() {
  zmLayer.clearLayers();
  Object.keys(zmMarkers).forEach(k => delete zmMarkers[k]);
  const pts = [];
  zmZones.filter(z => z.Latitude != null && z.Longitude != null).forEach(z => {
    const m = L.circleMarker([z.Latitude, z.Longitude], { radius: 8 + z.Gap_Score / 8, color: GAP_COLOR[z.Alert_Level], weight: z.Escalated ? 4 : 2, fillOpacity: .45 })
      .bindPopup(`<b>${escZ(z.Zone_Name)}</b><br>${escZ(z.Alert_Level)} · gap score ${z.Gap_Score}<br>Coverage ${pct(z.Coverage_Ratio)}<br>Last delivery ${fmtHours(z.Hours_Since_Last_Delivery)} ago<br>Open reports ${z.Open_Reports}`)
      .on('click', () => selectZone(z.Zone_ID, true)).addTo(zmLayer);
    zmMarkers[z.Zone_ID] = m; pts.push([z.Latitude, z.Longitude]);
  });
  if (pts.length && !zmFitted) { zmMap.fitBounds(pts, { padding: [40, 40], maxZoom: 10 }); zmFitted = true; }
}

function renderAlerts(alerts) {
  $z('zmAlerts').innerHTML = alerts.map(a => `
    <div class="pm-alert ${escZ(a.Severity)} ${escZ(a.Status)}">
      <b>${escZ(a.Zone_Name || 'All zones')}</b> <span class="badge ${a.Severity === 'Critical' ? 'Critical' : 'Warning'}">${escZ(a.Severity)}</span><br>${escZ(a.Message)}
      <div class="row"><small>${new Date(a.Created_At).toLocaleString()}${a.Status === 'Acknowledged' ? ' · acknowledged by ' + escZ(a.Acknowledged_By_Name || '') : ''}</small>
        ${a.Status === 'Open' && canWrite ? `<button class="btn-sm" data-ack="${a.Alert_ID}">Acknowledge</button>` : ''}</div>
    </div>`).join('') || '<div class="pm-empty">No active alerts for this disaster.</div>';
  $z('zmAlerts').querySelectorAll('[data-ack]').forEach(b => b.onclick = async () => {
    b.disabled = true;
    try { await api(`/alerts/${b.dataset.ack}/acknowledge`, { method: 'POST' }); zmMsg('Alert acknowledged.', 'success'); await zmLoad(); }
    catch (e) { zmMsg(e.message, 'error'); b.disabled = false; }
  });
}

function renderTable() {
  if (!zmZones.length) { $z('zmTable').innerHTML = '<tbody><tr><td class="pm-empty">No coverage data yet.</td></tr></tbody>'; return; }
  $z('zmTable').innerHTML = `<thead><tr><th>Zone</th><th>Status</th><th>Gap score</th><th>Coverage</th><th>Delivered / forecast</th><th>In transit</th><th>Last delivery</th><th>Open reports</th></tr></thead><tbody>
    ${zmZones.map(z => `<tr data-zone="${escZ(z.Zone_ID)}" class="${z.Zone_ID === zmSelected ? 'sel' : ''}">
      <td><b>${escZ(z.Zone_Name)}</b><br><small class="muted">${escZ(z.Division || '')}</small></td>
      <td><span class="badge ${escZ(z.Alert_Level)}">${escZ(z.Alert_Level)}</span>${z.Escalated ? '<br><small class="muted" title="' + escZ(z.Escalation_Reason) + '">escalated</small>' : ''}</td>
      <td><b>${z.Gap_Score}</b></td>
      <td><span class="pm-bar"><b style="width:${Math.round((z.Coverage_Ratio || 0) * 100)}%"></b></span>${pct(z.Coverage_Ratio)}</td>
      <td>${z.Delivered_Value != null ? money(z.Delivered_Value) + ' / ' + money(z.Demand_Value) : '<small class="muted">recalculate for detail</small>'}</td>
      <td>${z.In_Transit_Value != null ? money(z.In_Transit_Value) : '—'}</td>
      <td>${fmtHours(z.Hours_Since_Last_Delivery)} ago</td><td>${z.Open_Reports}</td></tr>`).join('')}</tbody>`;
  $z('zmTable').querySelectorAll('tbody tr').forEach(tr => tr.onclick = () => selectZone(tr.dataset.zone, true));
}

async function selectZone(id, scroll) {
  zmSelected = id; renderTable();
  if (zmMarkers[id]) zmMarkers[id].openPopup();
  let d;
  try { d = await api(`/coverage/${encodeURIComponent(id)}?disaster_id=${encodeURIComponent($z('zmDisaster').value)}`); }
  catch (e) { zmMsg(e.message, 'error'); return; }
  const c = d.Components;
  const comp = c ? `<div class="pm-comp">
      <div><small>Demand shortage (50%)</small><b>${pct(c.D)}</b></div><div><small>Delivery inactivity (25%)</small><b>${pct(c.T)}</b></div>
      <div><small>Emergency reports (15%)</small><b>${pct(c.E)}</b></div><div><small>Zone risk (10%) · ${escZ(d.Risk_Level || '')}</small><b>${pct(c.R)}</b></div></div>`
    : '<p class="pm-note">This is an older stored snapshot. Press "Recalculate coverage" to see the score breakdown.</p>';
  const res = (d.Resources || []).map(r => `<tr><td>${escZ(r.Resource_Name)}</td><td>${Number(r.Demand).toLocaleString()}</td><td>${Number(r.Delivered).toLocaleString()}</td>
      <td>${Number(r.In_Transit).toLocaleString()}</td><td>${Number(r.Remaining).toLocaleString()}</td><td>${r.Demand ? pct(Math.min(r.Delivered / r.Demand, 1)) : '—'}</td></tr>`).join('');
  const ships = (d.Shipments || []).map(s => `<tr><td>${escZ(s.Dis_ID)}</td><td>${escZ(s.Resource_Name)}</td><td>${Number(s.Quantity).toLocaleString()}</td><td><span class="pill ${s.Dis_Status === 'Delivered' ? 'ok' : 'warn'}">${escZ(s.Dis_Status)}</span></td></tr>`).join('');
  $z('zmDetail').hidden = false;
  $z('zmDetail').innerHTML = `
    <div class="fc-heading"><div><h3 style="margin:0">${escZ(d.Zone_Name)} <span class="badge ${escZ(d.Alert_Level)}">${escZ(d.Alert_Level)}</span></h3>
      <small class="muted">Gap score ${d.Gap_Score} · ${d.Escalated ? 'escalated: ' + escZ(d.Escalation_Reason) + ' · ' : ''}${d.As_Of ? 'evaluated as of ' + escZ(d.As_Of) : 'calculated ' + new Date(d.Computed_At).toLocaleString()}</small></div></div>
    ${comp}
    <div class="pm-detail-grid">
      <div><h3>Delivered versus forecast demand</h3>${res ? `<div class="table-wrap" style="overflow:auto"><table><thead><tr><th>Resource</th><th>Forecast</th><th>Delivered</th><th>In transit</th><th>Remaining</th><th>Covered</th></tr></thead><tbody>${res}</tbody></table></div>` : '<p class="pm-note">No resource breakdown stored for this snapshot.</p>'}
        <h3 style="margin-top:16px">Recent shipments</h3>${ships ? `<div class="table-wrap" style="overflow:auto"><table><thead><tr><th>Delivery</th><th>Resource</th><th>Quantity</th><th>Status</th></tr></thead><tbody>${ships}</tbody></table></div>` : '<p class="pm-note">No shipments to this zone yet.</p>'}</div>
      <div><h3>Coverage history</h3><div class="chartbox"><canvas id="zmHistory"></canvas></div></div>
    </div>`;
  if (zmHistoryChart) zmHistoryChart.destroy();
  const h = d.History || [];
  zmHistoryChart = new Chart($z('zmHistory'), {
    type: 'line',
    data: { labels: h.map(x => new Date(x.Computed_At).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) + ' ' + new Date(x.Computed_At).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })),
      datasets: [
        { label: 'Gap score', data: h.map(x => x.Gap_Score), borderColor: '#ef4444', backgroundColor: '#ef444422', tension: .25, yAxisID: 'y' },
        { label: 'Coverage %', data: h.map(x => x.Coverage_Ratio == null ? null : Math.round(x.Coverage_Ratio * 100)), borderColor: '#16a34a', tension: .25, yAxisID: 'y' }] },
    options: { maintainAspectRatio: false, scales: { y: { min: 0, max: 100 } }, plugins: { legend: { position: 'bottom' } } }
  });
  if (scroll) $z('zmDetail').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

$z('zmDisaster').onchange = () => { zmSelected = null; zmFitted = false; zmLoad(false).catch(e => zmMsg(e.message, 'error')); };
$z('zmDataTime').onclick = () => {
  const t = $z('zmDataTime').dataset.time;
  if (!t) { zmMsg('There is no delivery or report data for this disaster yet.', 'error'); return; }
  $z('zmAsOf').value = t.replace(' ', 'T').slice(0, 16);
  zmMsg('Evaluation time set to the newest data (' + t + '). Press "Recalculate coverage".', '');
};
$z('zmRecalc').onclick = async () => {
  const btn = $z('zmRecalc'); btn.disabled = true; zmMsg('Calculating…');
  try {
    const body = { disaster_id: $z('zmDisaster').value || null, as_of: $z('zmAsOf').value || null };
    const r = await api('/coverage/recalculate', { method: 'POST', body });
    const a = r.alerts;
    zmMsg(`Calculated ${r.zones.length} zones as of ${r.as_of}: ${r.summary.Critical} Critical, ${r.summary.Watch} Watch, ${r.summary.OK} OK. Alerts: ${a.created} new, ${a.updated} updated, ${a.resolved} resolved. Forecast used: ${r.forecast_source}.`, 'success');
    await zmLoad();
  } catch (e) { zmMsg(e.message, 'error'); } finally { btn.disabled = false; }
};

zmLoadDisasters().then(() => zmLoad(false)).catch(e => zmMsg(e.message, 'error'));
setInterval(() => { if (document.visibilityState === 'visible') zmLoad().catch(() => {}); }, 60000);
