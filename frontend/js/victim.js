if (user && user.Role !== 'Victim') location.replace('dashboard.html');

const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"]/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[ch]));

renderLayout('My Relief Portal').innerHTML = `
  <div class="vp">
    <div class="card">
      <h3>Nearest shelter with free space</h3>
      <div id="shelter">Finding the nearest shelter...</div>
      <button type="button" class="btn-ghost" id="loc" style="margin-top:14px">📍 Use my current location</button>
    </div>

    <div class="card">
      <h3>Request goods</h3>
      <form id="reqForm" class="form-grid">
        <label>What do you need?
          <select id="cat" required>
            <option value="">Choose...</option>
            <option value="Food">Food</option>
            <option value="Water">Drinking water</option>
            <option value="Medical">Medicine</option>
            <option value="Shelter">Shelter items (tent, blanket)</option>
            <option value="Other">Other</option>
          </select></label>
        <label>Details (what and how much)
          <textarea id="details" rows="3" maxlength="500" placeholder="For example: rice and drinking water for 3 days" required></textarea></label>
        <div class="err" id="reqMsg"></div>
        <button>Send request</button>
      </form>
    </div>
  </div>`;

let gps = null;

async function loadShelter() {
  try {
    const r = await api('/me/shelters' + (gps ? `?lat=${gps.lat}&lng=${gps.lng}` : ''));
    const s = r.shelters[0];
    $('shelter').innerHTML = s ? `
      <b>${esc(s.Address)}</b>
      <div class="meta">${esc(s.Zone_Name || '')} · ${s.Distance_Km.toFixed(1)} km away</div>
      <div class="big">${s.Free_Spaces}</div>
      <div class="meta">places left out of ${s.Capacity}</div>
      <div class="meta" style="margin-top:8px">${r.origin.source === 'gps'
        ? 'Measured from your current location'
        : 'Measured from the centre of your zone. Press the button below for a more exact result.'}</div>`
      : '<p class="meta">No shelter with free space was found near you. Please send a request below.</p>';
  } catch (x) {
    $('shelter').innerHTML = `<p class="err">${esc(x.message)}</p>`;
  }
}

$('loc').onclick = () => {
  if (!navigator.geolocation) { $('shelter').insertAdjacentHTML('beforeend', '<p class="err">Your browser does not support location.</p>'); return; }
  navigator.geolocation.getCurrentPosition(
    pos => { gps = { lat: pos.coords.latitude, lng: pos.coords.longitude }; loadShelter(); },
    () => { $('shelter').insertAdjacentHTML('beforeend', '<p class="err">Could not get your location. Please allow location access in the browser.</p>'); },
    { enableHighAccuracy: true, timeout: 10000 });
};

$('reqForm').onsubmit = async e => {
  e.preventDefault();
  const msg = $('reqMsg');
  msg.style.color = '';
  msg.textContent = '';
  const body = { category: $('cat').value, details: $('details').value.trim() };
  if (gps) { body.lat = gps.lat; body.lng = gps.lng; }
  try {
    await api('/me/requests', { method: 'POST', body });
    msg.style.color = 'var(--ok)';
    msg.textContent = 'Request sent. A relief coordinator will review it.';
    $('details').value = '';
    $('cat').value = '';
  } catch (x) { msg.textContent = x.message; }
};

loadShelter();