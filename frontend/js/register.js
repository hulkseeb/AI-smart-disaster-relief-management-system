const $ = id => document.getElementById(id);

$('f').onsubmit = async e => {
  e.preventDefault();
  if ($('pw').value !== $('cf').value) { $('err').textContent = 'Passwords do not match'; return; }
  try {
    const r = await api('/auth/register-victim', {
      method: 'POST',
      body: { nid: $('nid').value.trim(), phone: $('phone').value.trim(), password: $('pw').value }
    });
    localStorage.setItem('user', JSON.stringify(r.user));
    alert(`Account created. Your username is ${r.username}. Please remember it.`);
    location.href = 'victim.html';
  } catch (x) { $('err').textContent = x.message; }
};