// Feature 5: Skill and Distance-Based Volunteer Matching
const vmRoot = renderLayout('Volunteer Matching' + (user && user.Role === 'Coordinator' && user.Divisions ? ' · ' + user.Divisions.replaceAll(',', ', ') : ''));
const vmWrite = ['Admin', 'Coordinator'].includes(user && user.Role);
const vmVolunteer = user && user.Role === 'Volunteer';
const $v = id => document.getElementById(id);
const escV = x => String(x ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const whenV = x => x ? new Date(x).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—';
function vmMsg(text, kind = '') { const m = $v('vmMessage'); if (m) { m.textContent = text; m.className = 'fc-message ' + kind; } }

// ================= volunteer view: only my own tasks =================
if (vmVolunteer) {
  vmRoot.innerHTML = `<section class="card"><h3>My tasks</h3><p class="pm-note" style="margin:-6px 0 12px">Tasks a coordinator assigned to you. Mark a task completed when you finish so you can be matched again.</p>
    <div id="vmMessage" class="fc-message" aria-live="polite"></div><div class="table-wrap"><table id="vmMine"><tbody><tr><td>Loading…</td></tr></tbody></table></div></section>`;
  const loadMine = async () => {
    const { tasks } = await api('/matching/my-tasks');
    $v('vmMine').innerHTML = tasks.length ? `<thead><tr><th>Task</th><th>Zone</th><th>Skill</th><th>Urgency</th><th>Due</th><th>Status</th><th></th></tr></thead><tbody>${tasks.map(t => `<tr>
      <td><b>${escV(t.Title)}</b></td><td>${escV(t.Zone_Name)}</td><td>${escV(t.Required_Skill)}</td><td><span class="vm-urg u${t.Urgency}">${t.Urgency}</span></td><td>${whenV(t.Due_At)}</td>
      <td><span class="pill ${t.Assignment_Status === 'Completed' ? 'ok' : 'warn'}">${escV(t.Assignment_Status)}</span></td>
      <td>${t.Assignment_Status === 'Accepted' ? `<button class="btn-sm" data-done="${t.Assignment_ID}">Mark completed</button>` : ''}</td></tr>`).join('')}</tbody>`
      : '<tbody><tr><td class="pm-empty">No tasks are assigned to you right now.</td></tr></tbody>';
    $v('vmMine').querySelectorAll('[data-done]').forEach(b => b.onclick = async () => {
      b.disabled = true;
      try { await api(`/matching/my-tasks/${b.dataset.done}/complete`, { method: 'POST' }); vmMsg('Task marked as completed. Thank you.', 'success'); await loadMine(); }
      catch (e) { vmMsg(e.message, 'error'); b.disabled = false; }
    });
  };
  loadMine().catch(e => vmMsg(e.message, 'error'));
} else {
// ================= coordinator / admin / NGO view =================
vmRoot.innerHTML = `
  <section class="card" style="margin-bottom:16px">
    <div class="pm-toolbar" style="grid-template-columns:minmax(220px,1.5fr) auto auto">
      <label>Disaster<select id="vmDisaster"></select></label>
      <button id="vmAuto" type="button">Match all open tasks</button>
      <button id="vmNew" type="button" class="btn-ghost">New task</button>
    </div>
    <p class="pm-note">Score out of 100 = skill (40) + distance (30, falls to 0 at 60 km) + availability (20) + vehicle (up to 10). The most urgent task picks its volunteers first and nobody is offered to two tasks in one run.</p>
  </section>
  <div id="vmMessage" class="fc-message" aria-live="polite"></div>
  <section class="cards" id="vmStats"></section>
  <section class="card" id="vmCompare" style="margin-bottom:16px" hidden></section>
  <div class="vm-split">
    <section class="card"><div class="fc-heading"><h3 style="margin:0">Open tasks, most urgent first</h3><small class="muted" id="vmCount"></small></div>
      <div class="table-wrap vm-tasks"><table id="vmTasks" class="pm-table"><tbody><tr><td>Loading…</td></tr></tbody></table></div></section>
    <section class="card" id="vmDetail"><div class="pm-empty">Select a task to see the best volunteers for it.</div></section>
  </div>
  <dialog id="vmDialog"><form method="dialog" id="vmForm"><h3>New volunteer task</h3>
    <label>Title<input id="vmTitle" maxlength="150" required placeholder="e.g. Translator needed at shelter"></label>
    <label>Zone<select id="vmZone"></select></label>
    <label>Skill needed<select id="vmSkill"></select></label>
    <label>Urgency (1 low, 5 critical)<select id="vmUrg"><option>5</option><option selected>4</option><option>3</option><option>2</option><option>1</option></select></label>
    <label>People needed<input id="vmPeople" type="number" min="1" max="50" value="1"></label>
    <p id="vmDialogMsg" class="err" role="alert" style="min-height:1.4em;margin:0 0 8px"></p>
    <div class="actions"><button type="button" class="btn-ghost" id="vmCancel">Cancel</button><button type="button" id="vmCreate">Create task</button></div></form></dialog>`;
if (!vmWrite) { $v('vmAuto').hidden = true; $v('vmNew').hidden = true; }

let vmTasks = [], vmSel = null, vmMap = null, vmLayer = null;
const URG = { 5: 'Critical', 4: 'High', 3: 'Medium', 2: 'Low', 1: 'Low' };
const SEG = [['skill', 40, '#2563eb'], ['distance', 30, '#16a34a'], ['availability', 20, '#7c3aed'], ['vehicle', 10, '#f59e0b']];

async function vmMeta() {
  const m = await api('/matching/meta');
  $v('vmDisaster').innerHTML = m.disasters.map(d => `<option value="${escV(d.Disaster_ID)}">${escV(d.Disaster_Name)}${d.Status === 'Ongoing' ? ' (ongoing)' : ''}</option>`).join('') || '<option value="">No disaster</option>';
  $v('vmSkill').innerHTML = m.skills.map(s => `<option>${escV(s)}</option>`).join('');
  $v('vmZone').innerHTML = m.zones.map(z => `<option value="${escV(z.Zone_ID)}">${escV(z.Zone_Name)}</option>`).join('');
}

async function vmLoad() {
  const did = $v('vmDisaster').value;
  if (!did) return;
  const o = await api('/matching/overview?disaster_id=' + encodeURIComponent(did));
  vmTasks = o.tasks; const s = o.stats;
  $v('vmStats').innerHTML = [['Open tasks', s.open_tasks, '#2563eb'], ['Volunteers still needed', s.open_slots, '#7c3aed'], ['Urgent (4 or 5)', s.urgent_open, '#ef4444'],
    ['Volunteers available', `${s.volunteers_available}/${s.volunteers_total}`, '#16a34a'], ['Fully staffed tasks', s.assigned_tasks, '#f59e0b']]
    .map(([k, v, c]) => `<div class="card stat" style="--c:${c}"><span>${k}</span><b>${v}</b></div>`).join('');
  $v('vmCount').textContent = `${vmTasks.length} tasks`;
  $v('vmAuto').disabled = s.open_tasks === 0;
  $v('vmAuto').title = s.open_tasks === 0 ? 'This disaster has no open tasks. Create one with New task.' : '';
  renderTasks();
  if (vmSel && vmTasks.some(t => t.Task_ID === vmSel)) selectTask(vmSel); else { vmSel = null; $v('vmDetail').innerHTML = '<div class="pm-empty">Select a task to see the best volunteers for it.</div>'; }
}

function renderTasks() {
  $v('vmTasks').innerHTML = vmTasks.length ? `<thead><tr><th>Urgency</th><th>Task</th><th>Skill</th><th>Staffed</th><th>Offer</th></tr></thead><tbody>${vmTasks.map(t => `
    <tr data-task="${t.Task_ID}" class="${t.Task_ID === vmSel ? 'sel' : ''}">
      <td><span class="vm-urg u${t.Urgency}" title="${URG[t.Urgency]}">${t.Urgency}</span></td>
      <td><b>${escV(t.Title)}</b><br><small class="muted">${escV(t.Zone_Name)} · due ${whenV(t.Due_At)}</small></td>
      <td>${escV(t.Required_Skill || '—')}</td>
      <td><span class="pill ${t.Slots_Open === 0 ? 'ok' : 'warn'}">${t.Staffed}/${t.People_Needed}</span></td>
      <td>${t.Top_Suggestion ? `<small>${escV(t.Top_Suggestion.Full_Name)}<br><b>${t.Top_Suggestion.Match_Score}</b></small>` : '<small class="muted">none yet</small>'}</td></tr>`).join('')}</tbody>`
    : '<tbody><tr><td class="pm-empty">No open tasks for this disaster.' + (vmWrite ? ' Use "New task" to add one.' : '') + '</td></tr></tbody>';
  $v('vmTasks').querySelectorAll('tbody tr[data-task]').forEach(tr => tr.onclick = () => selectTask(+tr.dataset.task));
}

function scoreBar(c) {
  return `<div class="vm-bar" title="skill ${c.skill} + distance ${c.distance} + availability ${c.availability} + vehicle ${c.vehicle}">${SEG.map(([k, max, col]) => `<i style="width:${(c[k] / 100) * 100}%;background:${col}"></i>`).join('')}</div>`;
}

async function selectTask(id) {
  vmSel = id; renderTasks();
  const box = $v('vmDetail'); box.innerHTML = '<div class="pm-empty">Finding the best volunteers…</div>';
  try {
    const [cand, asg] = await Promise.all([api(`/matching/tasks/${id}/candidates?limit=8`), api(`/matching/tasks/${id}/assignments`)]);
    const t = cand.task, assigned = asg.assignments.filter(a => ['Accepted', 'Completed'].includes(a.Status));
    box.innerHTML = `
      <div class="fc-heading"><div><h3 style="margin:0">${escV(t.Title)}</h3><small class="muted">${escV(t.Zone_Name)} · needs ${escV(t.Required_Skill)} · urgency ${t.Urgency} (${URG[t.Urgency]}) · ${t.Staffed}/${t.People_Needed} staffed</small></div>
        ${vmWrite && t.Slots_Open > 0 ? '<button class="btn-sm" id="vmSuggest" type="button">Save top matches as offers</button>' : ''}</div>
      ${assigned.length ? `<h3 style="margin-top:14px">Assigned</h3>${assigned.map(a => `<div class="vm-row"><div><b>${escV(a.Full_Name)}</b> <small class="muted">${escV(a.Skill)} · ${escV(a.Phone || '')}</small><br><small class="muted">${escV(a.Score_Detail || '')}</small></div>
        <div><span class="pill ${a.Status === 'Completed' ? 'ok' : 'warn'}">${a.Status}</span> ${vmWrite && a.Status === 'Accepted' ? `<button class="btn-sm btn-ghost" data-complete="${a.Assignment_ID}">Complete</button>` : ''}</div></div>`).join('')}` : ''}
      <div class="vm-legend">${SEG.map(([k, , col]) => `<span><i style="background:${col}"></i>${k}</span>`).join('')}</div>
      <h3>Best matches ${t.Slots_Open === 0 ? '<small class="muted">(task is fully staffed)</small>' : ''}</h3>
      ${cand.candidates.length ? cand.candidates.map(c => `<div class="vm-row">
        <div style="min-width:0"><b>${escV(c.Full_Name)}</b> <small class="muted">${escV(c.Volunteer_ID)} · ${escV(c.Skill)}${c.Has_Vehicle && c.Has_Vehicle !== 'None' ? ' · ' + escV(c.Has_Vehicle) : ''}</small>
          ${scoreBar(c.Components)}<small class="muted">${escV(c.Explanation)}</small></div>
        <div class="vm-score"><b>${c.Match_Score}</b><small>/100</small>${vmWrite && t.Slots_Open > 0 ? `<br><button class="btn-sm" data-assign="${escV(c.Volunteer_ID)}">Assign</button>` : ''}</div></div>`).join('')
        : '<p class="pm-note">No eligible volunteer: everyone with this skill is busy or more than 100 km away.</p>'}
      <p class="pm-note">Not shown: ${cand.excluded.busy} busy, ${cand.excluded.no_skill} without a matching skill, ${cand.excluded.too_far} too far away.</p>
      <div id="vmMap" class="vm-map"></div>`;
    drawMatchMap(t, cand.candidates);
    const sug = $v('vmSuggest'); if (sug) sug.onclick = async () => { sug.disabled = true; try { await api(`/matching/tasks/${id}/suggest`, { method: 'POST' }); vmMsg('Offers saved for this task.', 'success'); await vmLoad(); } catch (e) { vmMsg(e.message, 'error'); sug.disabled = false; } };
    box.querySelectorAll('[data-assign]').forEach(b => b.onclick = async () => { b.disabled = true; try { await api(`/matching/tasks/${id}/assign`, { method: 'POST', body: { volunteer_id: b.dataset.assign } }); vmMsg('Volunteer assigned. They are now marked busy.', 'success'); await vmLoad(); } catch (e) { vmMsg(e.message, 'error'); b.disabled = false; } });
    box.querySelectorAll('[data-complete]').forEach(b => b.onclick = async () => { b.disabled = true; try { await api(`/matching/assignments/${b.dataset.complete}/complete`, { method: 'POST' }); vmMsg('Task work marked as completed. The volunteer is available again.', 'success'); await vmLoad(); } catch (e) { vmMsg(e.message, 'error'); b.disabled = false; } });
  } catch (e) { box.innerHTML = `<p class="err">${escV(e.message)}</p>`; }
}

function drawMatchMap(task, cands) {
  const el = $v('vmMap'); if (!el || typeof L === 'undefined') return;
  vmMap = initMap('vmMap'); vmLayer = L.layerGroup().addTo(vmMap);
  const pts = [];
  if (task.Latitude != null) { L.circleMarker([task.Latitude, task.Longitude], { radius: 11, color: '#ef4444', fillOpacity: .6 }).bindPopup(`<b>Task:</b> ${escV(task.Title)}`).addTo(vmLayer); pts.push([task.Latitude, task.Longitude]); }
  cands.forEach((c, i) => { if (c.Latitude == null) return; L.circleMarker([c.Latitude, c.Longitude], { radius: 7, color: '#2563eb', fillOpacity: .6 }).bindPopup(`#${i + 1} ${escV(c.Full_Name)}<br>${c.Match_Score}/100 · ${c.Distance_Km} km`).addTo(vmLayer); pts.push([c.Latitude, c.Longitude]); });
  if (pts.length) vmMap.fitBounds(pts, { padding: [30, 30], maxZoom: 11 });
}

function showComparison(r) {
  const row = (label, a, b, unit = '', better = 'high') => { const win = better === 'high' ? a > b : a < b; return `<tr><td>${label}</td><td><b class="${win ? 'ok-text' : ''}">${a}${unit}</b></td><td>${b}${unit}</td></tr>`; };
  const s = r.smart, b = r.baseline;
  $v('vmCompare').hidden = false;
  $v('vmCompare').innerHTML = `<h3>Smart matching versus nearest volunteer</h3>
    <p class="pm-note" style="margin:-6px 0 10px">${r.tasks_matched} of ${r.tasks_total} tasks received offers. The baseline picks the nearest free volunteer and ignores skills.</p>
    <div class="table-wrap"><table><thead><tr><th></th><th>Smart matching</th><th>Nearest volunteer</th></tr></thead><tbody>
      ${row('Average match score', s.avg_score, b.avg_score)}${row('Right skill', s.skill_match_rate, b.skill_match_rate, '%')}${row('Exact skill', s.exact_skill_rate, b.exact_skill_rate, '%')}
      ${row('Slots filled', s.fill_rate, b.fill_rate, '%')}${row('Average distance', s.avg_distance_km, b.avg_distance_km, ' km', 'low')}</tbody></table></div>
    ${r.unfilled.length ? `<p class="pm-note">${r.unfilled.length} task(s) could not be fully staffed with suitable available volunteers, for example "${escV(r.unfilled[0].Title)}" (${r.unfilled[0].Missing} missing). The smart matcher never sends someone without a matching skill just to fill a slot, which is why its fill rate can be lower.</p>` : ''}`;
}

$v('vmDisaster').onchange = () => { vmSel = null; vmLoad().catch(e => vmMsg(e.message, 'error')); };
$v('vmAuto').onclick = async () => {
  const b = $v('vmAuto'); b.disabled = true; vmMsg('Matching…');
  try { const r = await api('/matching/auto', { method: 'POST', body: { disaster_id: $v('vmDisaster').value || null } }); showComparison(r); vmMsg(`Offers created for ${r.tasks_matched} of ${r.tasks_total} tasks. Review them and press Assign.`, 'success'); await vmLoad(); }
  catch (e) { vmMsg(e.message, 'error'); } finally { b.disabled = false; }
};
$v('vmNew').onclick = () => { $v('vmDialogMsg').textContent = ''; $v('vmDialog').showModal(); $v('vmTitle').focus(); };
$v('vmCancel').onclick = () => $v('vmDialog').close();
$v('vmCreate').onclick = async () => {
  const dlgErr = t => { $v('vmDialogMsg').textContent = t; };      // errors must show INSIDE the dialog, the page behind it is covered
  const title = $v('vmTitle').value.trim(), people = +$v('vmPeople').value;
  if (!$v('vmDisaster').value) return dlgErr('Choose a disaster first.');
  if (title.length < 3) return dlgErr('Give the task a title of at least 3 characters.');
  if (!$v('vmZone').value) return dlgErr('Choose a zone.');
  if (!Number.isInteger(people) || people < 1 || people > 50) return dlgErr('People needed must be a whole number from 1 to 50.');
  const btn = $v('vmCreate'); btn.disabled = true; dlgErr('');
  try {
    const r = await api('/matching/tasks', { method: 'POST', body: { zone_id: $v('vmZone').value, title, required_skill: $v('vmSkill').value, urgency: +$v('vmUrg').value, people_needed: people, disaster_id: $v('vmDisaster').value } });
    $v('vmDialog').close(); $v('vmTitle').value = ''; vmSel = r.Task_ID;
    vmMsg('Task created. Here are the best volunteers for it.', 'success'); await vmLoad();
  } catch (e) { dlgErr(e.message); } finally { btn.disabled = false; }
};
vmMeta().then(vmLoad).catch(e => vmMsg(e.message, 'error'));
}
