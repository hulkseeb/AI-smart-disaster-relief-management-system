// Feature 4: Verified Delivery Tracking (receipt code / QR verification and confirmation)
const dtRoot = renderLayout('Delivery Tracking');
dtRoot.innerHTML = `
  <section class="cards" id="dtStats"></section>
  <section class="card" style="margin-bottom:16px">
    <h3>Verify and confirm a delivery</h3>
    <p class="pm-note" style="margin:-6px 0 12px">Scan the QR code on the shipment or type the receipt code. Only the receiving side confirms a delivery.</p>
    <div class="dt-verify">
      <label>Receipt code<input id="dtCode" placeholder="RC-XXXX-XXXX-XXXX-XXXX" autocomplete="off" spellcheck="false"></label>
      <button id="dtVerify" type="button">Verify code</button>
      <button id="dtScan" type="button" class="btn-ghost">Scan QR code</button>
    </div>
    <div id="dtResult" aria-live="polite"></div>
  </section>
  <section class="card">
    <div class="fc-heading"><h3 style="margin:0">Shipments</h3><button class="btn-ghost btn-sm" id="dtRefresh" type="button">Refresh</button></div>
    <div class="dt-filter" style="margin-top:12px">
      <select id="dtStatus"><option value="">All statuses</option><option>In Transit</option><option>Delivered</option><option>Pending</option></select>
      <input id="dtSearch" placeholder="Search delivery ID, zone or resource">
    </div>
    <div class="table-wrap"><table id="dtTable"><tbody><tr><td>Loading…</td></tr></tbody></table></div>
  </section>
  <dialog id="dtDialog"><div id="dtDialogBody"></div><div class="actions"><button type="button" class="btn-ghost" id="dtDialogClose">Close</button></div></dialog>
  <dialog id="dtScanDialog" class="dt-scan"><h3>Scan the QR code</h3><video id="dtVideo" playsinline muted></video>
    <p class="pm-note" id="dtScanNote">Point the camera at the QR code. Camera access needs HTTPS or localhost.</p>
    <div class="actions"><button type="button" class="btn-ghost" id="dtScanClose">Cancel</button></div></dialog>`;

const $d = id => document.getElementById(id);
const escD = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const numD = v => Number(v || 0).toLocaleString();
const when = v => v ? new Date(v).toLocaleString() : '—';
const pillClass = s => s === 'Delivered' ? 'ok' : s === 'In Transit' ? 'warn' : s === 'Cancelled' ? 'bad' : '';
const isReceiver = user && user.Role === 'Volunteer';
let dtMethod = 'MANUAL';   // becomes QR when the code came from a scan or from a QR link

function extractCode(text) {  // accepts a bare code or the verification URL held in the QR code
  const m = String(text || '').match(/[?&]receipt=([^&#\s]+)/);
  return (m ? decodeURIComponent(m[1]) : String(text || '')).trim();
}

async function dtLoadList() {
  const q = new URLSearchParams();
  if ($d('dtStatus').value) q.set('status', $d('dtStatus').value);
  if ($d('dtSearch').value.trim()) q.set('q', $d('dtSearch').value.trim());
  const { summary, deliveries } = await api('/delivery?' + q);
  $d('dtStats').innerHTML = [['Total shipments', summary.total, '#2563eb'], ['Delivered', summary.delivered, '#16a34a'],
    ['In transit', summary.in_transit, '#f59e0b'], ['Pending', summary.pending, '#7c3aed']]
    .map(([k, v, c]) => `<div class="card stat" style="--c:${c}"><span>${k}</span><b>${numD(v)}</b></div>`).join('');
  $d('dtTable').innerHTML = deliveries.length ? `<thead><tr><th>Delivery</th><th>Resource</th><th>Quantity</th><th>Destination</th><th>From</th><th>Status</th><th>Confirmed</th><th></th></tr></thead><tbody>
    ${deliveries.map(d => `<tr><td><b>${escD(d.Dis_ID)}</b></td><td>${escD(d.Resource_Name)}</td><td>${numD(d.Quantity)} ${escD(d.Unit || '')}</td>
      <td>${escD(d.Zone_Name)}</td><td>${escD(d.Organization_Name || '—')}</td><td><span class="pill ${pillClass(d.Dis_Status)}">${escD(d.Dis_Status)}</span></td>
      <td>${d.Confirmed_At ? when(d.Confirmed_At) + '<br><small class="muted">' + escD(d.Confirmed_By || '') + '</small>' : '—'}</td>
      <td style="white-space:nowrap"><button class="btn-ghost btn-sm" data-view="${escD(d.Dis_ID)}">Details</button>
        ${!isReceiver && d.state === 'ready' && d.can_confirm ? `<button class="btn-sm" data-use="${escD(d.Receipt_Code)}">Confirm</button>` : ''}</td></tr>`).join('')}</tbody>`
    : '<tbody><tr><td class="pm-empty">No shipments match.</td></tr></tbody>';
  $d('dtTable').querySelectorAll('[data-view]').forEach(b => b.onclick = () => openDetails(b.dataset.view));
  $d('dtTable').querySelectorAll('[data-use]').forEach(b => b.onclick = () => { $d('dtCode').value = b.dataset.use; dtMethod = 'MANUAL'; verifyCode(); window.scrollTo({ top: 0, behavior: 'smooth' }); });
}

function facts(d) {
  return `<div class="dt-facts">
    <div><small>Delivery</small><b>${escD(d.Dis_ID)}</b></div>
    <div><small>Resource</small><b>${escD(d.Resource_Name)} · ${numD(d.Quantity)} ${escD(d.Unit || '')}</b></div>
    <div><small>Destination</small><b>${escD(d.Zone_Name)}</b></div>
    <div><small>Sent by</small><b>${escD(d.Organization_Name || '—')}</b></div>
    <div><small>Dispatched</small><b>${when(d.Delivered_At)}</b></div>
    <div><small>Status</small><b><span class="pill ${pillClass(d.Dis_Status)}">${escD(d.Dis_Status)}</span></b></div></div>`;
}

async function verifyCode() {
  const raw = extractCode($d('dtCode').value);
  const box = $d('dtResult');
  if (!raw) { box.innerHTML = '<div class="dt-result bad">Enter or scan a receipt code first.</div>'; return; }
  $d('dtCode').value = raw;
  box.innerHTML = '<div class="dt-result">Checking…</div>';
  try {
    const d = await api('/delivery/verify/' + encodeURIComponent(raw));
    let action;
    if (d.state === 'already_delivered') action = `<p>This delivery was already confirmed on ${when(d.Confirmed_At)}${d.Confirmed_By ? ' by ' + escD(d.Confirmed_By) : ''}. It cannot be confirmed again.</p>`;
    else if (!d.can_confirm) action = `<p>${escD(d.cannot_confirm_reason || 'You cannot confirm this delivery.')}</p>`;
    else action = `<div class="dt-confirm">
        <label>Name of the person receiving<input id="dtReceiver" maxlength="100" placeholder="Full name" autocomplete="off"></label>
        <label>Shelter or contact reference (optional)<input id="dtRef" maxlength="100" placeholder="Shelter ID, phone or ID card number"></label>
        <button id="dtConfirm" type="button">Confirm delivery</button></div>
        <p class="pm-note">By confirming you state that this shipment arrived. Your name, the time and the method are written to the tamper-evident ledger and cannot be changed afterwards.</p>`;
    box.innerHTML = `<div class="dt-result"><b>Receipt found</b>${facts(d)}${action}<div id="dtConfirmMsg" class="fc-message" aria-live="polite"></div></div>`;
    const btn = $d('dtConfirm');
    if (btn) btn.onclick = () => confirmDelivery(raw, btn);
  } catch (e) { box.innerHTML = `<div class="dt-result bad"><b>${escD(e.message)}</b></div>`; }
}

async function confirmDelivery(code, btn) {
  const receiver = $d('dtReceiver').value.trim(), msg = $d('dtConfirmMsg');
  if (receiver.length < 2) { msg.textContent = 'Enter the name of the person receiving the delivery.'; msg.className = 'fc-message error'; return; }
  btn.disabled = true; msg.textContent = 'Saving…'; msg.className = 'fc-message';
  try {
    const r = await api('/delivery/confirm', { method: 'POST', body: { receipt_code: code, receiver_name: receiver, recipient_reference: $d('dtRef').value.trim() || null, method: dtMethod } });
    const cov = r.coverage ? ` Zone coverage updated: gap score ${r.coverage.Gap_Score} (${r.coverage.Alert_Level}).` : (r.coverage_error ? ' ' + r.coverage_error : '');
    $d('dtResult').innerHTML = `<div class="dt-result"><b>Delivery confirmed.</b><p>${escD(r.Message)}${escD(cov)}</p>
      <p class="pm-note">Ledger hash <span class="hash">${escD(r.Ledger_Hash.slice(0, 24))}…</span> linked to <span class="hash">${escD(r.Previous_Hash.slice(0, 24))}…</span></p></div>`;
    $d('dtCode').value = ''; dtMethod = 'MANUAL';
    dtLoadList();
  } catch (e) { msg.textContent = e.message; msg.className = 'fc-message error'; btn.disabled = false; }
}

async function openDetails(id) {
  const body = $d('dtDialogBody'); body.innerHTML = 'Loading…'; $d('dtDialog').showModal();
  try {
    const d = await api('/delivery/' + encodeURIComponent(id));
    const c = d.confirmation, l = d.ledger_entry;
    body.innerHTML = `<h3>Delivery ${escD(d.Dis_ID)}</h3>${facts(d)}
      ${d.Receipt_Code ? `<p>Receipt code <b class="code">${escD(d.Receipt_Display)}</b></p>` : '<p class="muted">The receipt code is held by the courier.</p>'}
      ${d.Receipt_Code && !isReceiver && d.Dis_Status === 'In Transit' ? `<div class="dt-qr"><img alt="QR code for receipt ${escD(d.Receipt_Display)}" src="${API}/delivery/${encodeURIComponent(d.Dis_ID)}/qr.svg"></div><p class="pm-note" style="text-align:center">The QR code holds only a verification link with the receipt code.</p>` : ''}
      ${c ? `<h3>Confirmation</h3><div class="dt-facts"><div><small>Received by</small><b>${escD(c.Receiver_Name)}</b></div><div><small>Reference</small><b>${escD(c.Recipient_Reference || '—')}</b></div>
        <div><small>Method</small><b>${escD(c.Method)}</b></div><div><small>Confirmed</small><b>${when(c.Confirmed_At)}</b></div></div>` : ''}
      ${l ? `<h3>Ledger</h3><p class="hash">dispatch hash ${escD(l.Record_Hash)}</p>` : ''}
      ${c ? `<p class="hash">confirmation hash ${escD(c.Record_Hash)}</p>` : ''}`;
  } catch (e) { body.innerHTML = `<p class="err">${escD(e.message)}</p>`; }
}

// ---- camera scanning: BarcodeDetector where the browser has it, jsQR as the fallback
let scanStream = null, scanTimer = null;
function stopScan() { clearInterval(scanTimer); if (scanStream) scanStream.getTracks().forEach(t => t.stop()); scanStream = null; if ($d('dtScanDialog').open) $d('dtScanDialog').close(); }
function loadJsQR() {
  return window.jsQR ? Promise.resolve() : new Promise((res, rej) => {
    const s = document.createElement('script'); s.src = 'https://cdn.jsdelivr.net/npm/jsqr@1.4.0/dist/jsQR.js'; s.onload = res; s.onerror = () => rej(new Error('Could not load the QR reader.')); document.head.appendChild(s);
  });
}
async function startScan() {
  const note = $d('dtScanNote');
  $d('dtScanDialog').showModal();
  try {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error('This browser cannot open the camera here. Use HTTPS or localhost, or type the code.');
    scanStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
    const video = $d('dtVideo'); video.srcObject = scanStream; await video.play();
    const detector = 'BarcodeDetector' in window ? new BarcodeDetector({ formats: ['qr_code'] }) : null;
    if (!detector) await loadJsQR();
    const canvas = document.createElement('canvas'), ctx = canvas.getContext('2d', { willReadFrequently: true });
    scanTimer = setInterval(async () => {
      if (video.readyState < 2) return;
      let text = null;
      if (detector) { const found = await detector.detect(video).catch(() => []); text = found[0] && found[0].rawValue; }
      else { canvas.width = video.videoWidth; canvas.height = video.videoHeight; ctx.drawImage(video, 0, 0); const img = ctx.getImageData(0, 0, canvas.width, canvas.height); const r = window.jsQR(img.data, img.width, img.height); text = r && r.data; }
      if (text) { stopScan(); $d('dtCode').value = extractCode(text); dtMethod = 'QR'; verifyCode(); }
    }, 350);
  } catch (e) { note.textContent = e.message || 'Could not start the camera.'; }
}

$d('dtVerify').onclick = () => { dtMethod = 'MANUAL'; verifyCode(); };
$d('dtCode').onkeydown = e => { if (e.key === 'Enter') { dtMethod = 'MANUAL'; verifyCode(); } };
$d('dtScan').onclick = startScan;
$d('dtScanClose').onclick = stopScan;
$d('dtScanDialog').addEventListener('close', () => { clearInterval(scanTimer); if (scanStream) scanStream.getTracks().forEach(t => t.stop()); scanStream = null; });
$d('dtDialogClose').onclick = () => $d('dtDialog').close();
$d('dtRefresh').onclick = () => dtLoadList().catch(e => alert(e.message));
$d('dtStatus').onchange = () => dtLoadList();
let dtTimer; $d('dtSearch').oninput = () => { clearTimeout(dtTimer); dtTimer = setTimeout(dtLoadList, 300); };

// A QR code opens this page as delivery-tracking.html?receipt=RC-...
const fromLink = new URLSearchParams(location.search).get('receipt');
if (fromLink) { $d('dtCode').value = fromLink; dtMethod = 'QR'; }
dtLoadList().then(() => { if (fromLink) verifyCode(); }).catch(e => { $d('dtTable').innerHTML = `<tbody><tr><td class="err">${escD(e.message)}</td></tr></tbody>`; });
