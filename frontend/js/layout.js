const A = 'Admin', C = 'Coordinator', N = 'NGO_Officer', V = 'Volunteer', P = 'Victim';
const MENU = [
  ['Operations'],
  ['📊 Live Dashboard','dashboard.html',[A,C,N]], ['📈 Demand Forecast','forecast.html',[A,C]], ['🧪 AI Evaluation','evaluation.html',[A,C,N]],
  ['🧮 Allocation Plans','allocation.html',[A,C,N]], ['🚨 Unreached Zones','zone-monitoring.html',[A,C,N]],
  ['🙋 Volunteer Matching','volunteer-matching.html',[A,C,N,V]], ['📦 Deliveries','delivery-tracking.html',[A,C,N,V]], ['🔗 Ledger','delivery-ledger.html',[A,C]],
  ['Management'],
  ['🗺️ Zones','crud.html?e=zone',[A,C]], ['🏕️ Shelters','crud.html?e=shelter',[A,C]],
  ['👥 Victims','crud.html?e=victim',[A,C]], ['🙋 Volunteers','crud.html?e=volunteer',[A,C]],
  ['🏢 Organizations','crud.html?e=organization',[A,C]]
];

function renderLayout(title) {
  requireLogin();
  if (!user) return document.createElement('div');
  const page = location.pathname.split('/').pop();
  const isVictim = user.Role === P;

  // victims only ever see their own portal
  if (isVictim && page !== 'victim.html') {
    location.replace('victim.html');
    return document.createElement('div');
  }

  const cur = ['delivery-tracking.html', 'zone-monitoring.html', 'delivery-ledger.html', 'volunteer-matching.html'].includes(page) ? page : page + location.search;
  const visible = MENU.filter(m => m.length === 1 || m[2].includes(user.Role));
  const links = visible.map((m, i) => m.length === 1
    ? (visible[i + 1] && visible[i + 1].length > 1 ? `<small>${m[0]}</small>` : '')
    : `<a href="${m[1]}" class="${m[1] === cur ? 'active' : ''}">${m[0]}</a>`).join('');

  const sidebar = isVictim ? '' : `<nav id="sidebar"><div class="brand"><i>🌊</i>Relief Manager</div>${links}</nav>`;
  const app = document.getElementById('app');
  app.classList.toggle('no-side', isVictim);
  app.innerHTML = `
    ${sidebar}
    <div>
      <header id="topbar"><h2>${title}</h2>
        <div class="user"><div style="text-align:right;line-height:1.2"><b style="color:var(--text)">${user.Full_Name}</b><br><small>${user.Role.replace('_',' ')}${user.Divisions ? ' · ' + user.Divisions.replaceAll(',', ', ') : ''}</small></div>
        <div class="avatar">${user.Full_Name[0].toUpperCase()}</div>
        <button class="btn-ghost" onclick="openPw()">Change password</button>
        <button class="btn-ghost" onclick="logout()">Logout</button></div></header>
      <main id="content"></main>
    </div>`;

  // Change-password popup
  document.body.insertAdjacentHTML('beforeend', `
    <dialog id="pwDlg">
      <form id="pwForm">
        <h3>Change password</h3>
        <div class="fgrid" style="grid-template-columns:1fr">
          <label>Current password<input type="password" id="pwCur" required autocomplete="current-password"></label>
          <label>New password (at least 8 characters)<input type="password" id="pwNew" required minlength="8" autocomplete="new-password"></label>
          <label>Confirm new password<input type="password" id="pwConf" required autocomplete="new-password"></label>
        </div>
        <div class="err" id="pwErr" style="margin-top:10px"></div>
        <div class="actions">
          <button type="button" class="btn-ghost" id="pwCancel">Cancel</button>
          <button type="submit">Update password</button>
        </div>
      </form>
    </dialog>`);

  const dlg = document.getElementById('pwDlg');
  const err = document.getElementById('pwErr');
  document.getElementById('pwCancel').onclick = () => dlg.close();
  document.getElementById('pwForm').onsubmit = async e => {
    e.preventDefault();
    err.style.color = '';
    const cur = document.getElementById('pwCur').value;
    const nw = document.getElementById('pwNew').value;
    const cf = document.getElementById('pwConf').value;
    if (nw !== cf) { err.textContent = 'New passwords do not match'; return; }
    if (nw.length < 8) { err.textContent = 'New password must be at least 8 characters'; return; }
    try {
      await api('/auth/change-password', { method: 'POST', body: { current_password: cur, new_password: nw } });
      err.style.color = 'var(--ok)';
      err.textContent = 'Password changed successfully';
      setTimeout(() => dlg.close(), 1200);
    } catch (x) {
      err.textContent = x.message;
    }
  };

  return document.getElementById('content');
}

function openPw() {
  document.getElementById('pwForm').reset();
  const err = document.getElementById('pwErr');
  err.textContent = '';
  err.style.color = '';
  document.getElementById('pwDlg').showModal();
}