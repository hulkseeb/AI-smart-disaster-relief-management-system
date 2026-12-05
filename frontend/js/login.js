document.getElementById('f').onsubmit = async e => {
  e.preventDefault();
  try {
    const r = await api('/auth/login', { method: 'POST', body: { username: u.value.trim(), password: p.value } });
    localStorage.setItem('user', JSON.stringify(r.user));
    location.href = r.user.Role === 'Victim' ? 'victim.html' : 'dashboard.html';
  } catch (x) { err.textContent = x.message; }
};