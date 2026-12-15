// Feature 4: tamper-evident ledger verification and audit view
const dlRoot = renderLayout('Delivery Ledger Verification');
dlRoot.innerHTML = `
  <div class="dl-banner" id="dlBanner"><div class="mark">…</div><div><h3>Checking the ledger</h3><p>Recomputing every hash.</p></div></div>
  <section class="cards" id="dlStats"></section>
  <div class="dl-actions">
    <button id="dlVerify" type="button">Verify ledger</button>
    <button id="dlCheckpoint" type="button" class="btn-ghost" hidden>Create checkpoint</button>
    <button type="button" class="btn-ghost" onclick="location.href='${API}/ledger/export?format=json'">Download audit report (JSON)</button>
    <button type="button" class="btn-ghost" onclick="location.href='${API}/ledger/export?format=csv'">Download ledger (CSV)</button>
  </div>
  <div id="dlMessage" class="fc-message" aria-live="polite"></div>
  <section class="card" id="dlProblemsCard" style="margin-bottom:16px" hidden><h3>Integrity problems</h3><div class="table-wrap"><table id="dlProblems" class="dl-table"></table></div></section>
  <section class="card" style="margin-bottom:16px">
    <div class="fc-heading"><h3 style="margin:0">Ledger history</h3><small class="muted" id="dlCount"></small></div>
    <div class="dt-filter" style="margin-top:12px">
      <select id="dlFilter"><option value="">All entries</option><option value="problems">Only entries with problems</option></select>
      <input id="dlSearch" placeholder="Search delivery ID, receipt code or zone">
    </div>
    <div class="table-wrap"><table id="dlTable" class="dl-table"></table></div>
    <div class="actions" style="justify-content:center"><button class="btn-ghost btn-sm" id="dlMore" type="button" hidden>Show more</button></div>
  </section>
  <section class="card" style="margin-bottom:16px"><h3>Confirmation chain (newest 50)</h3><div class="table-wrap"><table id="dlConf" class="dl-table"></table></div></section>
  <section class="card"><h3>Checkpoints</h3>
    <p class="pm-note" style="margin:-6px 0 12px">A checkpoint records the newest entry of each chain. It exposes deletion of the newest records, which a hash chain cannot show on its own. Keep a copy of the latest checkpoint hash somewhere outside this system, for example in the audit report.</p>
    <div class="table-wrap"><table id="dlCp" class="dl-table"></table></div></section>`;

const $l = id => document.getElementById(id);
const escL = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const whenL = v => v ? new Date(v).toLocaleString() : 'never';
const shortHash = h => h ? `<span class="hash" title="${escL(h)}">${escL(h.slice(0, 14))}…</span>` : '—';
const vPill = s => s == null ? '<span class="muted">—</span>' : `<span class="pill ${s === 'OK' ? 'ok' : 'bad'}">${escL(s.replaceAll('_', ' '))}</span>`;
function dlMsg(t, k = '') { $l('dlMessage').textContent = t; $l('dlMessage').className = 'fc-message ' + k; }
if (user && user.Role === 'Admin') $l('dlCheckpoint').hidden = false;

let dlLimit = 100;

function renderIntegrity(i, last) {
  const ok = i.valid, b = $l('dlBanner');
  b.className = 'dl-banner ' + (ok ? 'ok' : 'bad');
  b.innerHTML = `<div class="mark">${ok ? '✓' : '!'}</div><div><h3>${ok ? 'Ledger intact' : 'Integrity problem detected'}</h3>
    <p>${escL(i.summary)}${i.problems_in_other_divisions ? ` ${i.problems_in_other_divisions} problem(s) are in divisions outside your scope.` : ''}</p></div>`;
  $l('dlStats').innerHTML = [['Dispatch entries', i.counts.dispatch_entries, '#2563eb'], ['Confirmations', i.counts.confirmation_entries, '#16a34a'],
    ['Checkpoints', i.counts.checkpoints, '#7c3aed'], ['Last successful verification', whenL(last.last_success_at), ok ? '#16a34a' : '#ef4444']]
    .map(([k, v, c]) => `<div class="card stat" style="--c:${c}"><span>${k}</span><b style="font-size:${typeof v === 'string' ? 17 : 30}px">${typeof v === 'number' ? v.toLocaleString() : v}</b></div>`).join('');
  $l('dlProblemsCard').hidden = !i.problems.length;
  $l('dlProblems').innerHTML = i.problems.length ? `<thead><tr><th>Chain</th><th>Problem</th><th>Delivery</th><th>Entry</th><th>What it means</th></tr></thead><tbody>
    ${i.problems.map(p => `<tr class="dl-problem"><td>${escL(p.chain)}</td><td>${vPill(p.status)}</td><td>${escL(p.dis_id || '—')}</td><td>${escL(p.entry_id ?? '—')}</td><td>${escL(p.detail)}</td></tr>`).join('')}</tbody>` : '';
}

async function dlLoad() {
  const q = new URLSearchParams({ limit: dlLimit });
  if ($l('dlFilter').value) q.set('status', $l('dlFilter').value);
  if ($l('dlSearch').value.trim()) q.set('q', $l('dlSearch').value.trim());
  const r = await api('/ledger?' + q);
  renderIntegrity(r.integrity, r.last_verification);
  $l('dlCount').textContent = `Showing ${r.entries.length} of ${r.total.toLocaleString()} entries, newest first`;
  $l('dlMore').hidden = r.entries.length >= r.total;
  $l('dlTable').innerHTML = r.entries.length ? `<thead><tr><th>#</th><th>Delivery</th><th>Receipt code</th><th>Zone</th><th>Resource</th><th>Status</th><th>Previous hash</th><th>Hash</th><th>Check</th></tr></thead><tbody>
    ${r.entries.map(e => `<tr><td>${e.Ledger_ID}</td><td><b>${escL(e.Dis_ID)}</b></td><td class="code">${escL(e.Receipt_Code || '—')}</td><td>${escL(e.Zone_Name || '—')}</td>
      <td>${escL(e.Resource_Name || '')} · ${Number(e.Quantity || 0).toLocaleString()}</td><td><span class="pill ${e.Dis_Status === 'Delivered' ? 'ok' : 'warn'}">${escL(e.Dis_Status || '—')}</span></td>
      <td>${shortHash(e.Prev_Hash)}</td><td>${shortHash(e.Record_Hash)}</td><td>${vPill(e.Verification_Status)}</td></tr>`).join('')}</tbody>`
    : '<tbody><tr><td class="pm-empty">No ledger entries match.</td></tr></tbody>';
  $l('dlConf').innerHTML = r.confirmations.length ? `<thead><tr><th>#</th><th>Delivery</th><th>Zone</th><th>Received by</th><th>Confirmed by (user)</th><th>Method</th><th>Time</th><th>Previous hash</th><th>Hash</th><th>Check</th></tr></thead><tbody>
    ${r.confirmations.map(c => `<tr><td>${c.Confirmation_ID}</td><td><b>${escL(c.Dis_ID)}</b></td><td>${escL(c.Zone_Name || '')}</td><td>${escL(c.Receiver_Name)}</td><td>${escL(c.Confirmed_By_User || '')}</td>
      <td>${escL(c.Method)}</td><td>${whenL(c.Confirmed_At)}</td><td>${shortHash(c.Prev_Hash)}</td><td>${shortHash(c.Record_Hash)}</td><td>${vPill(c.Verification_Status)}</td></tr>`).join('')}</tbody>`
    : '<tbody><tr><td class="pm-empty">No deliveries have been confirmed through receipt codes yet.</td></tr></tbody>';
  $l('dlCp').innerHTML = r.checkpoints.length ? `<thead><tr><th>#</th><th>Chain</th><th>Up to entry</th><th>Entries</th><th>Created</th><th>Checkpoint hash</th><th>Note</th></tr></thead><tbody>
    ${r.checkpoints.map(c => `<tr><td>${c.Checkpoint_ID}</td><td>${escL(c.Chain)}</td><td>${c.Latest_Entry_ID}</td><td>${c.Entry_Count}</td><td>${whenL(c.Created_At)}</td><td>${shortHash(c.Checkpoint_Hash)}</td><td>${escL(c.Note || '')}</td></tr>`).join('')}</tbody>`
    : '<tbody><tr><td class="pm-empty">No checkpoints yet.</td></tr></tbody>';
}

$l('dlVerify').onclick = async () => {
  const b = $l('dlVerify'); b.disabled = true; dlMsg('Verifying every entry…');
  try { const i = await api('/ledger/verify'); dlMsg(i.valid ? `Verified ${i.counts.dispatch_entries.toLocaleString()} dispatch entries and ${i.counts.confirmation_entries.toLocaleString()} confirmations. No problems found.` : i.summary, i.valid ? 'success' : 'error'); await dlLoad(); }
  catch (e) { dlMsg(e.message, 'error'); } finally { b.disabled = false; }
};
$l('dlCheckpoint').onclick = async () => {
  try { const r = await api('/ledger/checkpoint', { method: 'POST' }); dlMsg(r.message, 'success'); await dlLoad(); } catch (e) { dlMsg(e.message, 'error'); }
};
$l('dlMore').onclick = () => { dlLimit += 200; dlLoad().catch(e => dlMsg(e.message, 'error')); };
$l('dlFilter').onchange = () => { dlLimit = 100; dlLoad().catch(e => dlMsg(e.message, 'error')); };
let dlTimer; $l('dlSearch').oninput = () => { clearTimeout(dlTimer); dlTimer = setTimeout(() => { dlLimit = 100; dlLoad().catch(e => dlMsg(e.message, 'error')); }, 300); };
dlLoad().catch(e => { $l('dlBanner').innerHTML = `<div class="mark">!</div><div><h3>Could not load the ledger</h3><p>${escL(e.message)}</p></div>`; });
