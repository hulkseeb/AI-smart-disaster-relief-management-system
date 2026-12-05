const user = JSON.parse(localStorage.getItem('user') || 'null');
function requireLogin() { if (!user) location.href = 'login.html'; }
async function logout() {
  try { await api('/auth/logout', { method: 'POST' }); } catch (e) {}
  localStorage.removeItem('user');
  location.href = 'login.html';
}