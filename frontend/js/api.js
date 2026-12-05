// All backend calls go through here (FastAPI serves both the API and this frontend).
const API = '/api';

async function api(path, opts = {}) {
  const r = await fetch(API + path, {
    method: opts.method || 'GET',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: opts.body ? JSON.stringify(opts.body) : undefined
  });

  const d = await r.json().catch(() => ({ detail: 'Server error. Is the FastAPI server running?' }));

  if (r.status === 401 && !path.startsWith('/auth/')) {
    localStorage.clear();
    location.href = 'login.html';
  }

  if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'Invalid input');
  return d;
}