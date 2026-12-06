// Light / dark theme for every page. Loaded in <head> so the saved theme is applied before the page is drawn.
(function () {
  const KEY = 'theme';
  const root = document.documentElement;

  function saved() {
    try { return localStorage.getItem(KEY); } catch (e) { return null; }
  }
  function preferred() {
    return saved() || (window.matchMedia && matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  }
  function apply(t) {
    root.setAttribute('data-theme', t);
    document.querySelectorAll('.theme-btn').forEach(b => { b.textContent = t === 'dark' ? '☀️ Light' : '🌙 Dark'; });
    if (window.Chart) Chart.defaults.color = getComputedStyle(root).getPropertyValue('--muted').trim();
  }

  window.toggleTheme = function () {
    const next = root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    try { localStorage.setItem(KEY, next); } catch (e) {}
    apply(next);
    // redraw the dashboard charts so their text colour follows the theme
    if (typeof load === 'function' && document.getElementById('stockChart')) load();
  };

  root.setAttribute('data-theme', preferred());

  document.addEventListener('DOMContentLoaded', () => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn-ghost theme-btn';
    btn.onclick = window.toggleTheme;
    const bar = document.querySelector('#topbar .user');
    if (bar) {
      bar.insertBefore(btn, bar.querySelector('button'));   // top bar on logged-in pages
    } else {
      btn.classList.add('theme-float');                     // floating button on login / register
      document.body.appendChild(btn);
    }
    apply(root.getAttribute('data-theme'));
  });
})();