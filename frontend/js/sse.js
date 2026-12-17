// Real-time updates with Server-Sent Events (Feature 6).
// listen(onChange, onStatus) keeps the same name the dashboard already used.
//   onChange(reasons)  is called when the server says something changed, for example ['alerts', 'deliveries']
//   onStatus(state)    state is 'live', 'reconnecting' or 'polling' (fallback: refresh every 30 seconds)
function listen(onChange, onStatus) {
  let es = null, poll = null, timer = null, closed = false, first = true;
  const status = s => { try { if (onStatus) onStatus(s); } catch (e) { /* ignore */ } };
  const fire = reasons => { clearTimeout(timer); timer = setTimeout(() => { if (!closed) onChange(reasons); }, 400); };  // several quick changes become one refresh
  function startPolling() {
    if (!poll) poll = setInterval(() => onChange(['poll']), 30000);
    status('polling');
  }
  function connect() {
    if (typeof EventSource === 'undefined') { startPolling(); return; }
    es = new EventSource(API + '/stream');
    es.onopen = () => { if (poll) { clearInterval(poll); poll = null; } status('live'); };
    es.addEventListener('hello', () => { if (!first) fire(['all']); first = false; });   // after a reconnect, catch up on anything missed
    es.addEventListener('change', e => { try { fire(JSON.parse(e.data).reasons || ['all']); } catch (err) { fire(['all']); } });
    es.onerror = () => {
      status('reconnecting');                         // the browser retries by itself
      if (es.readyState === EventSource.CLOSED) startPolling();   // the server refused (for example logged out): fall back to polling
    };
  }
  connect();
  return { close() { closed = true; clearTimeout(timer); clearInterval(poll); if (es) es.close(); } };
}
