const division = user.Role === 'Coordinator' && user.Divisions ? ' · ' + user.Divisions.replaceAll(',', ', ') : '';
const el = renderLayout('Live Situation Dashboard' + division);
el.innerHTML = `
  <div class="live-bar"><span class="live-pill connecting" id="liveStatus">Connecting…</span><span id="liveInfo" class="muted"></span></div>
  <div class="cards" id="stats"></div>
  <div class="grid">
    <div class="card"><h3>Zone status map</h3><div id="map"></div></div>
    <div class="card"><h3>Active alerts</h3><div id="alerts"></div></div>
  </div>
  <div class="grid">
    <div class="card"><h3>Stock levels</h3>
      <p class="note">Stock value per resource (BDT million). Red = at least one store is at or below its low-stock level.</p>
      <div class="chartbox"><canvas id="stockChart"></canvas></div></div>
    <div class="card"><h3>Delivery progress</h3>
      <p class="note" id="deliveryNote"></p>
      <div class="chartbox"><canvas id="deliveryChart"></canvas></div></div>
  </div>
  <div class="grid">
    <div class="card"><h3>Top gap scores</h3><canvas id="chart" height="120"></canvas></div>
    <div class="card"><h3>Zones needing attention</h3><table id="tbl"></table></div>
  </div>
  <div class="card"><div class="fc-heading"><h3 style="margin:0">Event timeline</h3>
    <div class="tl-filters" id="tlFilters"></div></div><ol class="tl" id="timeline"><li class="muted">Loading…</li></ol></div>`;

Chart.defaults.color = getComputedStyle(document.documentElement).getPropertyValue('--muted').trim() || '#6b7a90';

const $ = id => document.getElementById(id);
const map = initMap('map'), layer = L.layerGroup().addTo(map);
let chart, stockChart, deliveryChart;

async function load() {
  const { zones, alerts, stock, delivery } = await api('/dashboard');

  // ---- stat cards ----
  const count = l => zones.filter(z => z.Alert_Level === l).length;
  const occ = zones.reduce((s, z) => s + +z.Shelter_Occupancy, 0);
  const cap = zones.reduce((s, z) => s + +z.Shelter_Capacity, 0);
  $('stats').innerHTML = [
    ['Total zones', zones.length, '#2563eb'], ['Critical', count('Critical'), '#ef4444'],
    ['Watch', count('Watch'), '#f59e0b'], ['Shelter occupancy', (cap ? Math.round(occ / cap * 100) : 0) + '%', '#7c3aed'],
    ['Open alerts', alerts.length, '#16a34a']
  ].map(([k, v, c]) => `<div class="card stat" style="--c:${c}"><span>${k}</span><b>${v}</b></div>`).join('');

  // ---- map + alerts ----
  drawZones(layer, zones);
  $('alerts').innerHTML = alerts.map(a =>
    `<div class="alert ${a.Severity}"><b>${a.Alert_Type.replace('_', ' ')}</b>${a.Message}</div>`).join('') || 'No alerts';

  if (user.Role === 'Coordinator' && zones.length && !window.fitted) {
    map.fitBounds(zones.map(z => [z.Latitude, z.Longitude]), { padding: [40, 40], maxZoom: 10 });
    window.fitted = true;
  }

  // ---- stock levels (horizontal bars, red when a store is low) ----
  if (stockChart) stockChart.destroy();
  stockChart = new Chart($('stockChart'), {
    type: 'bar',
    data: {
      labels: stock.map(s => s.Resource_Name),
      datasets: [{
        data: stock.map(s => +(s.Value / 1e6).toFixed(1)),
        backgroundColor: stock.map(s => s.Low_Count > 0 ? '#ef4444' : '#16a34a'),
        borderRadius: 8
      }]
    },
    options: {
      indexAxis: 'y', maintainAspectRatio: false,
      plugins: {
        legend: { display: false },
        tooltip: { callbacks: { label: c => {
          const s = stock[c.dataIndex];
          return [`${Number(s.Quantity).toLocaleString()} ${s.Unit} in ${s.Stores} stores`,
                  s.Low_Count ? `${s.Low_Count} store(s) low on stock` : 'No low-stock stores'];
        } } }
      },
      scales: {
        x: { grid: { color: 'rgba(128,128,128,.15)' }, title: { display: true, text: 'BDT million' } },
        y: { grid: { display: false } }
      }
    }
  });

  // ---- delivery progress (pie) ----
  if (deliveryChart) deliveryChart.destroy();
  if (delivery) {
    const vals = [delivery.delivered, delivery.in_transit, delivery.remaining];
    const total = vals.reduce((a, b) => a + b, 0) || 1;
    const pct = v => (v / total * 100).toFixed(1) + '%';
    $('deliveryNote').textContent = `${delivery.disaster} · measured by value (BDT) against forecast need`;
    deliveryChart = new Chart($('deliveryChart'), {
      type: 'pie',
      data: {
        labels: [`Delivered (${pct(vals[0])})`, `On the way (${pct(vals[1])})`, `Remaining (${pct(vals[2])})`],
        datasets: [{ data: vals.map(v => +(v / 1e6).toFixed(1)), backgroundColor: ['#16a34a', '#2563eb', '#f59e0b'], borderWidth: 0 }]
      },
      options: {
        maintainAspectRatio: false,
        plugins: {
          legend: { position: 'bottom' },
          tooltip: { callbacks: { label: c => `${c.parsed.toFixed(1)} million BDT` } }
        }
      }
    });
  } else {
    $('deliveryNote').textContent = 'No ongoing disaster found.';
  }

  // ---- gap score chart + table ----
  const top = [...zones].sort((a, b) => b.Gap_Score - a.Gap_Score).slice(0, 8);
  if (chart) chart.destroy();
  chart = new Chart($('chart'), {
    type: 'bar',
    data: { labels: top.map(z => z.Zone_Name),
      datasets: [{ data: top.map(z => z.Gap_Score), backgroundColor: top.map(z => GAP_COLOR[z.Alert_Level]), borderRadius: 8 }] },
    options: { plugins: { legend: { display: false } },
      scales: { y: { max: 100, grid: { color: 'rgba(128,128,128,.15)' } }, x: { grid: { display: false } } } }
  });

  $('tbl').innerHTML =
    '<tr><th>Zone</th><th>Gap</th><th>Status</th><th>Reports</th></tr>' +
    top.map(z => `<tr><td>${z.Zone_Name}</td><td>${z.Gap_Score}</td>
      <td><span class="badge ${z.Alert_Level}">${z.Alert_Level}</span></td><td>${z.Open_Reports}</td></tr>`).join('');
}

// show the real reason on the page instead of failing silently (for example MySQL not running)
function showError(x) {
  $('stats').innerHTML = `<div class="card" style="grid-column:1/-1;color:var(--crit)"><b>Could not load the dashboard:</b> ${x.message}</div>`;
}
// ---- event timeline (Feature 6) ----
const KIND = { alert: ['🚨', 'Alerts'], report: ['🆘', 'Reports'], delivery: ['✅', 'Deliveries'], dispatch: ['🚚', 'Dispatches'],
               volunteer: ['🙋', 'Volunteers'], coverage: ['📊', 'Coverage'], ledger: ['🔗', 'Ledger'] };
let tlEvents = [], tlFilter = 'all', tlSeen = null;
const tlEsc = x => String(x ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function ago(t) {
  const sec = Math.max(0, (Date.now() - new Date(t.replace(' ', 'T')).getTime()) / 1000);
  if (sec < 60) return 'just now';
  if (sec < 3600) return Math.floor(sec / 60) + ' min ago';
  if (sec < 86400) return Math.floor(sec / 3600) + ' h ago';
  return Math.floor(sec / 86400) + ' d ago';
}
function renderTimeline() {
  const kinds = [...new Set(tlEvents.map(e => e.kind))];
  $('tlFilters').innerHTML = ['all', ...kinds].map(k => `<button type="button" class="tl-chip ${tlFilter === k ? 'on' : ''}" data-k="${k}">${k === 'all' ? 'All' : (KIND[k] || ['', k])[1]}</button>`).join('');
  $('tlFilters').querySelectorAll('button').forEach(b => b.onclick = () => { tlFilter = b.dataset.k; renderTimeline(); });
  const shown = tlEvents.filter(e => tlFilter === 'all' || e.kind === tlFilter);
  $('timeline').innerHTML = shown.map(e => `<li class="tl-item ${tlSeen && !tlSeen.has(e.key) ? 'fresh' : ''}">
      <span class="tl-dot ${tlEsc(e.severity)}">${(KIND[e.kind] || ['•'])[0]}</span>
      <div><b>${tlEsc(e.title)}</b>${e.zone ? ` <span class="muted">· ${tlEsc(e.zone)}</span>` : ''}<br><span>${tlEsc(e.detail || '')}</span></div>
      <time title="${tlEsc(e.time)}">${ago(e.time)}</time></li>`).join('') || '<li class="muted">No events yet.</li>';
}
async function loadTimeline() {
  const { events } = await api('/timeline?limit=40');
  const keys = new Set(events.map(e => e.key));
  renderTimelineFrom(events);
  tlSeen = keys;
}
function renderTimelineFrom(events) { tlEvents = events; renderTimeline(); }

// ---- live updates (Feature 6): the server pushes a message whenever something changes ----
const REASON = { alerts: 'alerts', reports: 'emergency reports', deliveries: 'deliveries', coverage: 'zone coverage', volunteers: 'volunteers',
                 stock: 'stock levels', shelters: 'shelter occupancy', ledger: 'ledger' };
function setLive(state) {
  const pill = $('liveStatus');
  pill.className = 'live-pill ' + (state === 'live' ? 'live' : state === 'polling' ? 'polling' : 'connecting');
  pill.textContent = state === 'live' ? '● Live' : state === 'polling' ? 'Updating every 30 s' : 'Reconnecting…';
}
async function refreshAll(reasons) {
  await Promise.all([load(), loadTimeline()]).catch(() => {});
  const names = (reasons || []).filter(r => REASON[r]).map(r => REASON[r]);
  $('liveInfo').textContent = 'Updated ' + new Date().toLocaleTimeString() + (names.length ? ' · changed: ' + names.join(', ') : '');
}
load().catch(showError);
loadTimeline().catch(() => { $('timeline').innerHTML = '<li class="muted">The timeline could not be loaded.</li>'; });
listen(refreshAll, setLive);
setInterval(() => { if (tlEvents.length) renderTimeline(); }, 60000);   // keep "5 min ago" labels fresh