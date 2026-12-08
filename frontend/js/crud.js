// Management pages: Create / Read / Update / Delete for 5 tables, using the FastAPI /api/{table} routes.
// Note: layout.js already defines a global "C" (Coordinator), so this file uses "CF" for its config.

const CFG = {
  zone: {
    title: 'Zones', pk: 'Zone_ID',
    show: ['Zone_ID', 'Zone_Name', 'District', 'Division', 'Population', 'Risk_Level'],
    fields: [['Zone_ID'], ['Zone_Name'], ['City'], ['District'], ['Upazila'], ['Division'],
      ['Population', 'number'], ['Risk_Level'], ['Latitude', 'number'], ['Longitude', 'number'], ['Elevation_m', 'number']]
  },
  shelter: {
    title: 'Shelters', pk: 'Shelter_ID',
    show: ['Shelter_ID', 'Zone_ID', 'Address', 'Capacity', 'Current_Occupancy', 'Status'],
    fields: [['Shelter_ID'], ['Zone_ID'], ['Address'], ['Contact_No'], ['Capacity', 'number'],
      ['Current_Occupancy', 'number'], ['Status', 'select', ['Active', 'Closed']], ['Latitude', 'number'], ['Longitude', 'number']]
  },
  victim: {
    title: 'Victims', pk: 'Victim_ID',
    show: ['Victim_ID', 'Full_Name', 'Age', 'Gender', 'Zone_ID', 'Shelter_ID', 'Medical_Status'],
    fields: [['Victim_ID'], ['NID', 'number'], ['Full_Name'], ['Age', 'number'], ['Gender', 'select', ['Male', 'Female', 'Other']],
      ['Family_Size', 'number'], ['Medical_Status'], ['Contact_No'], ['Zone_ID'], ['Shelter_ID'], ['Disaster_ID'],
      ['Is_Pregnant', 'select', ['0', '1']], ['Has_Disability', 'select', ['0', '1']], ['Arrival_Date', 'date']]
  },
  volunteer: {
    title: 'Volunteers', pk: 'Volunteer_ID',
    show: ['Volunteer_ID', 'Full_Name', 'Phone', 'Skill', 'Availability', 'Zone_ID'],
    fields: [['Volunteer_ID'], ['Full_Name'], ['Phone'], ['Gender', 'select', ['Male', 'Female', 'Other']], ['Skill'],
      ['Availability', 'select', ['Available', 'Busy']], ['Organization_ID'], ['Zone_ID'], ['Has_Vehicle'],
      ['Latitude', 'number'], ['Longitude', 'number']]
  },
  organization: {
    title: 'Organizations', pk: 'Organization_ID',
    show: ['Organization_ID', 'Organization_Name', 'Org_Type', 'Contact_No', 'Email'],
    fields: [['Organization_ID'], ['Organization_Name'], ['Org_Type'], ['Address'], ['Contact_No'], ['Email'],
      ['Latitude', 'number'], ['Longitude', 'number']]
  }
};

const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"]/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[ch]));

const ent = new URLSearchParams(location.search).get('e') || 'zone';
const CF = CFG[ent] || CFG.zone;
const canEdit = user.Role === 'Admin' || (user.Role === 'Coordinator' && ent !== 'organization');

renderLayout(CF.title).innerHTML = `
  <div class="card">
    <div class="toolbar">
      <input id="q" placeholder="Search ${CF.title.toLowerCase()}...">
      <span id="msg"></span>
      ${canEdit ? '<button id="add">+ Add new</button>' : ''}
    </div>
    <div style="overflow:auto"><table id="t"></table></div>
  </div>
  <dialog id="dlg">
    <form id="frm">
      <h3 id="ttl"></h3>
      <div class="fgrid" id="fields"></div>
      <div class="err" id="ferr" style="margin-top:10px"></div>
      <div class="actions">
        <button type="button" class="btn-ghost" id="cancel">Cancel</button>
        <button type="submit">Save</button>
      </div>
    </form>
  </dialog>`;

let rows = [];
let editing = null;

async function load() {
  try {
    rows = await api(`/${ent}?search=${encodeURIComponent($('q').value)}`);
  } catch (x) {
    $('t').innerHTML = `<tr><td style="color:var(--crit)">${esc(x.message)}</td></tr>`;
    return;
  }
  const head = '<tr>' + CF.show.map(c => `<th>${c.replaceAll('_', ' ')}</th>`).join('') + (canEdit ? '<th></th>' : '') + '</tr>';
  const body = rows.map((r, i) => '<tr>' + CF.show.map(c => `<td>${esc(r[c])}</td>`).join('') +
    (canEdit
      ? `<td style="white-space:nowrap"><button class="btn-sm" onclick="openForm(${i})">Edit</button> ` +
        `<button class="btn-sm btn-danger" onclick="del(${i})">Delete</button></td>`
      : '') + '</tr>').join('');
  $('t').innerHTML = head + (body || '<tr><td colspan="9" style="color:var(--muted)">No records found</td></tr>');
}

function flash(text) {
  $('msg').textContent = text;
  setTimeout(() => { $('msg').textContent = ''; }, 2500);
}

async function openForm(i) {
  editing = i == null ? null : rows[i];

  // when adding, ask the server which ID the new record will get
  let nextId = '';
  if (!editing) {
    try { nextId = (await api(`/${ent}/next-id`)).id; } catch (x) { nextId = ''; }
  }

  $('ttl').textContent = (editing ? 'Edit ' : 'Add ') + CF.title.replace(/s$/, '');
  $('ferr').textContent = '';
  const req = editing ? '' : 'required';   // all fields are required when adding

  $('fields').innerHTML = CF.fields.map(([name, type, opts]) => {
    const val = editing ? esc(editing[name]) : '';
    const label = name.replaceAll('_', ' ');

    if (name === CF.pk) {
      return `<label>${label}<input value="${editing ? val : nextId}" disabled></label>`;
    }
    if (name === 'Division' && user.Role === 'Coordinator' && user.Divisions) {
      const own = user.Divisions.split(',').map(o => `<option ${val === o ? 'selected' : ''}>${o}</option>`).join('');
      return `<label>${label}${editing ? '' : ' *'}<select name="${name}" required>${own}</select></label>`;
    }
    if (type === 'select') {
      const options = opts.map(o => `<option ${val === o ? 'selected' : ''}>${o}</option>`).join('');
      return `<label>${label}${editing ? '' : ' *'}<select name="${name}" ${req}><option value=""></option>${options}</select></label>`;
    }
    return `<label>${label}${editing ? '' : ' *'}<input name="${name}" type="${type || 'text'}" step="any" value="${val}" ${req}></label>`;
  }).join('');

  $('dlg').showModal();
}

async function del(i) {
  const id = rows[i][CF.pk];
  if (!confirm(`Delete ${id}? This cannot be undone.`)) return;
  try {
    await api(`/${ent}/${encodeURIComponent(id)}`, { method: 'DELETE' });
    flash('Deleted');
    load();
  } catch (x) {
    alert(x.message);
  }
}

$('frm').onsubmit = async e => {
  e.preventDefault();
  const body = Object.fromEntries(new FormData($('frm')));
  try {
    let msg = 'Updated';
    if (editing) {
      await api(`/${ent}/${encodeURIComponent(editing[CF.pk])}`, { method: 'PUT', body });
    } else {
      const res = await api(`/${ent}`, { method: 'POST', body });
      msg = `Created ${res.id}`;
    }
    $('dlg').close();
    flash(msg);
    load();
  } catch (x) {
    $('ferr').textContent = x.message;
  }
};

$('cancel').onclick = () => $('dlg').close();
$('q').oninput = () => {
  clearTimeout(window.searchTimer);
  window.searchTimer = setTimeout(load, 250);
};
if (canEdit) $('add').onclick = () => openForm(null);

load();