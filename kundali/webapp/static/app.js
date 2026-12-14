/* app.js - the whole client. No framework, no build step.
   Views are rendered from template strings into #view; navigation is
   hash-based so the PWA restores where you left off. */
'use strict';

const $ = (s) => document.querySelector(s);
const view = $('#view');
const state = { charts: [], places: [], summary: null, tab: 'snapshot',
                tzs: null, diagram: 'north', installer: null, health: null,
                weekOpen: false, sync: null, routeSeq: 0 };

const esc = (s) => String(s === null || s === undefined ? '' : s)
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

/* ------------------------------------------------------------- network */
async function api(path, opts) {
  const res = await fetch(path, Object.assign({
    headers: { 'Content-Type': 'application/json' }
  }, opts || {}));
  let data = null;
  try { data = await res.json(); } catch (e) { /* empty body */ }
  if (!res.ok) throw new Error((data && data.error) || `HTTP ${res.status}`);
  return data;
}

function toast(msg, isError) {
  const t = $('#toast');
  t.textContent = msg;
  t.className = 'toast' + (isError ? ' err' : '');
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { t.hidden = true; }, isError ? 5200 : 2600);
}

function busy(on, text) {
  $('#overlay-text').textContent = text || 'Working…';
  $('#overlay').hidden = !on;
}

/* A file from the server, and the name it asked to be saved under. */
async function fetchFile(url, fallbackName) {
  const res = await fetch(url);
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try { msg = (await res.json()).error || msg; } catch (e) { /* noop */ }
    throw new Error(msg);
  }
  const disp = res.headers.get('Content-Disposition') || '';
  const m = disp.match(/filename="([^"]+)"/);
  return { blob: await res.blob(), name: (m && m[1]) || fallbackName };
}

/* Saved through a blob: anchor - which is also what the Android app's
   bridge (apps/android/.../kundali-bridge.js) catches and turns into a save
   to Downloads, so keep it an <a download> click. */
async function download(url, fallbackName, label) {
  busy(true, label || 'Preparing your download…');
  try {
    const file = await fetchFile(url, fallbackName);
    const href = URL.createObjectURL(file.blob);
    const a = document.createElement('a');
    a.href = href;
    a.download = file.name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(href), 60000);
    toast('Downloaded ' + a.download);
  } catch (err) {
    toast(err.message, true);
  } finally {
    busy(false);
  }
}

/* Inside the Janma Kundali Android app, which defines window.kundaliApp
   (and gives the page navigator.share for files). A plain browser has
   neither, and sees none of what hangs off this. */
const inApp = () => Boolean(window.kundaliApp);

/* The phone's share sheet, with the report attached - Android app only. */
async function shareFile(url, fallbackName, label, title) {
  busy(true, label || 'Preparing the file…');
  try {
    const file = await fetchFile(url, fallbackName);
    const f = new File([file.blob], file.name, { type: file.blob.type });
    busy(false);
    await navigator.share({ files: [f], title: title || file.name });
  } catch (err) {
    if (err && err.name !== 'AbortError') toast(err.message, true);
  } finally {
    busy(false);
  }
}

/* -------------------------------------------------------------- pieces */
const kv = (rows) => `<div class="scroll-x"><table class="kv">${rows.map(
  (r) => `<tr><td>${esc(r[0])}</td><td>${esc(r[1])}</td></tr>`).join('')}
  </table></div>`;

const table = (head, rows, numCols) => `<div class="scroll-x"><table>
  <tr>${head.map((h, i) => `<th class="${(numCols || []).includes(i) ? 'num' : ''}">${esc(h)}</th>`).join('')}</tr>
  ${rows.map((r) => `<tr>${r.map((c, i) => `<td class="${(numCols || []).includes(i) ? 'num' : ''}">${esc(c)}</td>`).join('')}</tr>`).join('')}
  </table></div>`;

const hint = (text) => text ? `<p class="hint">${esc(text)}</p>` : '';

const card = (title, body, extra) => `<section class="card">
  ${title ? `<h2>${esc(title)}${extra ? `<span class="small muted">${esc(extra)}</span>` : ''}</h2>` : ''}
  ${body}</section>`;

/* `lo`/`hi` scale the bar; `weak`/`strong` are the classical reading
   thresholds that colour it. */
function bars(items, lo, hi, weak, strong) {
  return `<div class="bars">${items.map((it) => {
    const pct = Math.round(((it.value - lo) / Math.max(hi - lo, 1)) * 100);
    const cls = it.value >= strong ? 'high' : (it.value <= weak ? 'low' : '');
    return `<div class="b"><span>${esc(it.label)}</span>
      <div class="track"><i class="fill ${cls}" style="width:${Math.max(pct, 4)}%"></i></div>
      <span class="v">${esc(it.value)}</span></div>`;
  }).join('')}</div>`;
}

/* -------------------------------------------------------------- router */
const routes = [
  [/^$/, home],
  [/^new$/, () => form(null)],
  [/^data$/, dataView],
  [/^places$/, placesView],
  [/^places\/new$/, () => placeForm(null)],
  [/^places\/(\d+)\/edit$/, (id) => editPlace(id)],
  [/^chart\/(\d+)$/, (id) => chart(id)],
  [/^chart\/(\d+)\/edit$/, (id) => editChart(id)]
];

function go(hash) { location.hash = hash; }

async function route() {
  const path = location.hash.replace(/^#\/?/, '');
  state.routeSeq++;                 // whatever was polling for the last view
  $('#tabbar').hidden = true;
  $('#fab').hidden = true;
  view.classList.remove('has-tabs', 'has-fab');
  $('#bar-action').hidden = true;
  $('#back').hidden = path === '';
  for (const [re, fn] of routes) {
    const m = path.match(re);
    if (m) {
      try { await fn(m[1]); } catch (err) { fail(err); }
      view.scrollTop = 0;
      return;
    }
  }
  go('/');
}

function fail(err) {
  view.innerHTML = card('Something went wrong',
    `<p class="muted">${esc(err.message)}</p>
     <button class="btn" onclick="location.reload()">Reload</button>`);
}

/* The app bar always reads "Janma Kundali" - this names the view under
   it, and says nothing on the charts list, where the app name is the
   whole answer. */
function setTitle(t) {
  $('#subtitle').textContent = (t === 'Janma Kundali' || t === 'Loading…')
    ? '' : t;
}

/* The two top-level collections share the bottom bar the chart view uses,
   so "where am I" reads the same everywhere. */
const HOME_TABS = [['charts', '✳', 'Charts', '/'],
                   ['places', '◎', 'Places', '/places']];

function homeTabs(active) {
  const tabbar = $('#tabbar');
  tabbar.hidden = false;
  view.classList.add('has-tabs');
  tabbar.innerHTML = HOME_TABS.map(([key, glyph, label]) =>
    `<button data-go="${key}" class="${key === active ? 'on' : ''}">
       <span class="g">${glyph}</span>${esc(label)}</button>`).join('');
  tabbar.querySelectorAll('button').forEach((b) => {
    const target = HOME_TABS.find((t) => t[0] === b.dataset.go)[3];
    b.onclick = () => go(target);
  });
}

/* The add button belongs to the shell, not to the view it acts on: inside
   the scrolling pane it would scroll away with the list. Every route starts
   with it hidden, so a view that wants it says so. */
function showFab(label, target) {
  const fab = $('#fab');
  fab.hidden = false;
  view.classList.add('has-fab');
  fab.setAttribute('aria-label', label);
  fab.onclick = () => go(target);
}

function dataAction() {
  const action = $('#bar-action');
  action.hidden = false;
  action.textContent = '⋯';
  action.setAttribute('aria-label', 'Data and backup');
  action.onclick = () => go('/data');
}

/* ---------------------------------------------------------------- home */
async function home() {
  setTitle('Janma Kundali');
  dataAction();
  homeTabs('charts');

  const waiting = syncStatus();     // asked alongside, never waited on first
  state.charts = (await api('/api/charts')).charts;
  const cards = state.charts.map((c) => `
    <button class="list-card" data-id="${c.id}">
      <div class="nm">${esc(c.name)}</div>
      <div class="meta">${esc(c.birth_date)} · ${esc(c.birth_time)} · ${esc(c.tz)}</div>
      <div class="meta">${esc(c.place || `${(+c.lat).toFixed(2)}, ${(+c.lon).toFixed(2)}`)}
        · ${esc(c.ayanamsa)}</div>
    </button>`).join('');

  view.innerHTML = SYNC_SLOT + (state.charts.length ? `
    <input id="filter" type="search" placeholder="Search charts"
           autocomplete="off" style="margin-bottom:12px">
    <div id="cards">${cards}</div>` : `
    <div class="empty"><span class="glyph">✳</span>
      <p>No charts saved yet.</p>
      <p class="small">Add a birth date, time and place — the server keeps
         them in one SQLite file that every device you open this on shares.</p>
    </div>`);

  showFab('New chart', '/new');
  watchSync(waiting, renderSyncNotice);
  view.querySelectorAll('.list-card').forEach((el) => {
    el.onclick = () => go('/chart/' + el.dataset.id);
  });
  const filter = $('#filter');
  if (filter) {
    filter.oninput = () => {
      const q = filter.value.toLowerCase();
      view.querySelectorAll('.list-card').forEach((el) => {
        el.hidden = !el.textContent.toLowerCase().includes(q);
      });
    };
  }
}

/* -------------------------------------------------------------- places */
/* A place is a coordinate book entry: nothing is computed from it, it
   just fills a chart form in without a trip to a map app. */
async function ensurePlaces(force) {
  if (force || !state.places.length) {
    state.places = (await api('/api/places')).places;
  }
  return state.places;
}

async function ensureHealth() {
  if (!state.health) state.health = await api('/api/health');
  return state.health;
}

const placeCoords = (p) =>
  `${(+p.lat).toFixed(4)}, ${(+p.lon).toFixed(4)}`;

async function placesView() {
  setTitle('Places');
  dataAction();
  homeTabs('places');

  const waiting = syncStatus();
  const places = await ensurePlaces(true);
  const cards = places.map((p) => `
    <button class="list-card" data-id="${p.id}">
      <div class="nm">${esc(p.name)}</div>
      <div class="meta mono">${esc(placeCoords(p))}${
        p.tz ? ` · ${esc(p.tz)}` : ''}</div>
      ${p.notes ? `<div class="meta">${esc(p.notes)}</div>` : ''}
    </button>`).join('');

  view.innerHTML = SYNC_SLOT + (places.length ? `
    <input id="filter" type="search" placeholder="Search places"
           autocomplete="off" style="margin-bottom:12px">
    <div id="cards">${cards}</div>
    <p class="hint">Saved places show up as a picker on the chart form, so
      a birthplace is looked up once and reused.</p>` : `
    <div class="empty"><span class="glyph">◎</span>
      <p>No places saved yet.</p>
      <p class="small">Save the coordinates you keep re-typing — a
        birthplace, where you live now — and pick them from the chart
        form instead of looking them up again.</p>
    </div>`);

  showFab('New place', '/places/new');
  watchSync(waiting, renderSyncNotice);
  view.querySelectorAll('.list-card').forEach((el) => {
    el.onclick = () => go(`/places/${el.dataset.id}/edit`);
  });
  const filter = $('#filter');
  if (filter) {
    filter.oninput = () => {
      const q = filter.value.toLowerCase();
      view.querySelectorAll('.list-card').forEach((el) => {
        el.hidden = !el.textContent.toLowerCase().includes(q);
      });
    };
  }
}

async function editPlace(id) {
  placeForm((await api('/api/places/' + id)).place);
}

async function placeForm(rec) {
  setTitle(rec ? 'Edit place' : 'New place');
  const [tzs, health] = [await ensureTimezones(), await ensureHealth()];
  const v = rec || { name: '', lat: '', lon: '', tz: '', notes: '' };
  tzInit(v.tz, 'record');

  view.innerHTML = card(null, searchBox(health.geocoder) + `
    <label for="p-name">Place name</label>
    <input id="p-name" value="${esc(v.name)}"
           placeholder="Sirsi, Karnataka, India">
    <div class="row">
      <div><label for="p-lat">Latitude (+N)</label>
        <input id="p-lat" type="number" step="any" inputmode="decimal"
               value="${esc(v.lat)}"></div>
      <div><label for="p-lon">Longitude (+E)</label>
        <input id="p-lon" type="number" step="any" inputmode="decimal"
               value="${esc(v.lon)}"></div>
    </div>
    <button class="btn small" id="p-here" style="margin-top:10px">
      ◎ Use this device's location</button>
    <div id="tzbox"></div>
    <datalist id="tzlist">${tzs.map((t) => `<option value="${esc(t)}">`).join('')}</datalist>
    <label for="p-notes">Notes</label>
    <textarea id="p-notes" rows="2">${esc(v.notes)}</textarea>
    <div style="margin-top:18px">
      <button class="btn primary" id="p-save">${rec ? 'Save changes' : 'Save place'}</button>
      ${rec ? '<button class="btn danger" id="p-del">Delete place</button>' : ''}
    </div>`);

  renderTz();
  wireCoordTz('#p-lat', '#p-lon');
  wireSearch((hit) => {
    if (!$('#p-name').value.trim()) $('#p-name').value = hit.label;
    $('#p-lat').value = hit.lat;
    $('#p-lon').value = hit.lon;
    if (hit.tz) setTz(hit.tz, 'index');
    toast(`Filled from ${hit.label}`);
  });
  wireHere('#p-here', '#p-lat', '#p-lon');

  $('#p-save').onclick = async () => {
    const body = { name: $('#p-name').value, lat: $('#p-lat').value,
                   lon: $('#p-lon').value, tz: tzValue(),
                   notes: $('#p-notes').value };
    try {
      if (rec) await api('/api/places/' + rec.id,
                         { method: 'PUT', body: JSON.stringify(body) });
      else await api('/api/places',
                     { method: 'POST', body: JSON.stringify(body) });
      state.places = [];
      toast('Saved');
      go('/places');
    } catch (err) {
      toast(err.message, true);
    }
  };

  if (rec) {
    $('#p-del').onclick = async () => {
      if (!confirm(`Delete ${rec.name}?`)) return;
      await api('/api/places/' + rec.id, { method: 'DELETE' });
      state.places = [];
      toast('Deleted');
      go('/places');
    };
  }
}

/* ---------------------------------------------------------- timezone */
/* The zone is a fact about the birthplace, so it is inferred rather than
   asked for: a picked place brings its own, and typed coordinates get
   looked up. It is still shown, always, with where it came from — a
   chart cast in the wrong zone is wrong by hours, so this is the one
   inference the user must be able to see and overrule. */
const TZ_NOTES = { index: 'from the place index',
                   place: 'from the saved place',
                   coords: 'looked up from the birthplace',
                   record: 'saved with this chart',
                   manual: 'set by you' };

/* Lookups are async and the user keeps typing, so every change to the
   zone takes a ticket: a reply that is no longer the newest is dropped
   rather than allowed to overwrite what someone just chose by hand. */
let tzSeq = 0;

function tzInit(value, source) {
  tzSeq++;
  state.tz = { value: value || '', source: value ? (source || 'record') : null,
               editing: false, failed: null };
  if (!value && !(state.health && state.health.tz_lookup)) {
    state.tz.failed = 'lookup is off on this server';
  }
}

function tzValue() {
  const el = $('#tz-input');
  return el ? el.value.trim() : state.tz.value;
}

function setTz(value, source) {
  tzSeq++;
  state.tz = { value: value || '', source, editing: false, failed: null };
  renderTz();
}

/* Built once; every later change edits it in place. Re-rendering the
   whole box would destroy the input mid-edit — and it is reached by
   tabbing out of a coordinate field, which is exactly when a lookup
   fires. */
const TZ_BOX = `
  <div class="tzline" id="tz-line"></div>
  <div id="tz-edit" hidden>
    <input id="tz-input" list="tzlist" autocapitalize="off"
           autocomplete="off" spellcheck="false" placeholder="Asia/Kolkata">
    <p class="hint">An IANA zone name. Historical DST is applied from it,
      so this is the field that decides whether the chart is right.</p>
  </div>`;

function renderTz() {
  const box = $('#tzbox');
  if (!box) return;
  if (!$('#tz-line')) box.innerHTML = TZ_BOX;

  const t = state.tz;
  const known = !!t.value;
  const open = t.editing || (!known && !!t.failed);
  const note = known ? (TZ_NOTES[t.source] || '')
    : (t.failed || 'comes from the birthplace below');
  const toggle = known || t.editing;         // nothing to toggle otherwise

  const line = $('#tz-line');
  line.className = 'tzline' + (!known && t.failed ? ' warn' : '');
  line.innerHTML = `<span>Timezone</span>
    <b>${known ? esc(t.value) : '—'}</b>
    <span class="muted small">${esc(note)}</span>
    ${toggle ? `<button type="button" class="linkish" id="tz-toggle">${
      open ? 'Done' : 'Change'}</button>` : ''}`;

  $('#tz-edit').hidden = !open;
  const input = $('#tz-input');
  if (document.activeElement !== input) input.value = t.value;

  if (!toggle) return;
  $('#tz-toggle').onclick = () => {
    tzSeq++;                       // whatever a pending lookup says, this wins
    if (open) {                                      // closing
      const typed = tzValue();
      if (typed) { t.value = typed; t.source = 'manual'; t.failed = null; }
      t.editing = false;
    } else {
      t.editing = true;
    }
    renderTz();
    if (state.tz.editing) $('#tz-input').focus();
  };
}

/* Coordinates changed by hand: the zone follows them. */
function wireCoordTz(latSel, lonSel) {
  const attempt = async () => {
    const lat = $(latSel).value.trim(), lon = $(lonSel).value.trim();
    if (lat === '' || lon === '') return;
    if (!(state.health && state.health.tz_lookup)) {
      state.tz.failed = 'lookup is off on this server';
      return renderTz();
    }
    const mine = ++tzSeq;
    let failure;
    try {
      const out = await api(`/api/timezone?lat=${encodeURIComponent(lat)}`
                            + `&lon=${encodeURIComponent(lon)}`);
      if (mine !== tzSeq) return;              // superseded while in flight
      if (out.tz) return setTz(out.tz, 'coords');
      failure = out.reason || 'could not establish the zone';
    } catch (err) {
      failure = err.message;
    }
    if (mine !== tzSeq) return;
    state.tz.failed = failure;
    renderTz();
  };
  $(latSel).onchange = attempt;
  $(lonSel).onchange = attempt;
  return attempt;                    // callers may ask for it directly
}

/* ------------------------------------------------------- place lookup */
/* Optional by design: the server says whether it has a place index, and
   if it does not we simply do not offer the box. Coordinates typed in by
   hand remain the path that always works. */
function searchBox(geocoder) {
  if (!geocoder) {
    return `<p class="hint">Place search is switched off on this server —
      look the coordinates up in any map app and type them in.</p>`;
  }
  return `
    <label for="g-q">Find a city or town</label>
    <div class="row search-row">
      <input id="g-q" type="search" placeholder="Sirsi, Karnataka"
             autocomplete="off" enterkeyhint="search">
      <button class="btn small" id="g-go">Search</button>
    </div>
    <div id="g-out"></div>
    <p class="hint">Fills the coordinates and the timezone from
      ${esc(geocoder)}. The name you type is sent there when you press
      Search, and nothing else leaves this machine.</p>`;
}

function wireSearch(onPick) {
  const input = $('#g-q');
  const out = $('#g-out');
  if (!input) return;                       // lookup is switched off
  let hits = [];

  const run = async () => {
    const q = input.value.trim();
    if (!q) return toast('Type a city or town name first', true);
    out.innerHTML = '<p class="small muted">Searching…</p>';
    try {
      hits = (await api('/api/geocode?q=' + encodeURIComponent(q))).results;
    } catch (err) {
      hits = [];
      out.innerHTML = `<p class="small muted">${esc(err.message)}</p>`;
      return;
    }
    out.innerHTML = hits.length ? hits.map((h, i) => `
      <button class="pick" data-i="${i}">
        <b>${esc(h.label)}</b>
        <span class="mono">${esc(h.lat.toFixed(4))}, ${esc(h.lon.toFixed(4))}${
          h.tz ? ` · ${esc(h.tz)}` : ''}</span>
      </button>`).join('')
      : `<p class="small muted">Nothing found for “${esc(q)}”. Try the
         nearest larger town, or type the coordinates in.</p>`;
    out.querySelectorAll('.pick').forEach((b) => {
      b.onclick = () => { onPick(hits[+b.dataset.i]); out.innerHTML = ''; };
    });
  };

  $('#g-go').onclick = run;
  input.onkeydown = (ev) => {
    if (ev.key === 'Enter') { ev.preventDefault(); run(); }
  };
}

function wireHere(btnSel, latSel, lonSel) {
  $(btnSel).onclick = () => {
    if (!navigator.geolocation) return toast('No geolocation on this device', true);
    busy(true, 'Reading device location…');
    navigator.geolocation.getCurrentPosition((pos) => {
      busy(false);
      $(latSel).value = pos.coords.latitude.toFixed(4);
      $(lonSel).value = pos.coords.longitude.toFixed(4);
      toast('Filled from device GPS — edit if the birthplace differs');
    }, (err) => { busy(false); toast(err.message, true); },
      { timeout: 10000 });
  };
}

/* A year list on a numeric keypad, which has no comma and no space bar:
   the separator cannot be typed, so it is inferred from position - every
   fourth digit ends a year. Type 20262027, read "2026 2027". */
function groupYears(digits) {
  return digits.replace(/(\d{4})(?=\d)/g, '$1 ');
}

function wireYears(sel) {
  const el = $(sel);
  if (!el) return;
  el.value = groupYears(el.value.replace(/\D/g, ''));
  el.dataset.digits = el.value.replace(/\D/g, '').length;

  el.addEventListener('input', (e) => {
    let kept = el.value.slice(0, el.selectionStart).replace(/\D/g, '').length;
    let digits = el.value.replace(/\D/g, '');
    // Backspace onto an inserted space removes only the space, which we
    // would put straight back - so take the digit before it instead and
    // let the key do something.
    if (e.inputType === 'deleteContentBackward'
        && digits.length === Number(el.dataset.digits) && kept > 0) {
      digits = digits.slice(0, kept - 1) + digits.slice(kept);
      kept -= 1;
    }
    el.value = groupYears(digits);
    el.dataset.digits = digits.length;
    // Put the caret back after the same digit, counting past the spaces
    // this reflow may have moved.
    let at = 0;
    for (let seen = 0; at < el.value.length && seen < kept; at += 1) {
      if (el.value[at] !== ' ') seen += 1;
    }
    el.setSelectionRange(at, at);
  });
}

/* ---------------------------------------------------------------- form */
async function ensureTimezones() {
  if (!state.tzs) state.tzs = (await api('/api/timezones')).timezones;
  return state.tzs;
}

async function editChart(id) {
  const rec = (await api('/api/charts/' + id)).chart;
  form(rec);
}

async function form(rec) {
  setTitle(rec ? 'Edit chart' : 'New chart');
  const tzs = await ensureTimezones();
  const health = await ensureHealth();
  const places = await ensurePlaces();
  const v = rec || { name: '', birth_date: '', birth_time: '', tz: '',
                     lat: '', lon: '', place: '', ayanamsa: 'raman',
                     varsha_years: '', notes: '' };
  // Never the browser's zone: whoever is casting the chart is rarely
  // standing where the birth happened.
  tzInit(v.tz, 'record');

  const saved = places.length ? `
    <label for="f-saved">Saved place</label>
    <select id="f-saved">
      <option value="">— pick one —</option>
      ${places.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join('')}
    </select>` : '';

  view.innerHTML = card(null, `
    <label for="f-name">Name</label>
    <input id="f-name" value="${esc(v.name)}" autocomplete="name" placeholder="Whose chart is this?">
    <div class="row">
      <div><label for="f-date">Birth date</label>
        <input id="f-date" type="date" value="${esc(v.birth_date)}"></div>
      <div><label for="f-time">Local time</label>
        <input id="f-time" type="time" value="${esc(v.birth_time)}"></div>
    </div>
    <datalist id="tzlist">${tzs.map((t) => `<option value="${esc(t)}">`).join('')}</datalist>
    <h3>Birthplace</h3>
    ${saved}
    ${searchBox(health.geocoder)}
    <div class="row">
      <div><label for="f-lat">Latitude (+N)</label>
        <input id="f-lat" type="number" step="any" inputmode="decimal" value="${esc(v.lat)}"></div>
      <div><label for="f-lon">Longitude (+E)</label>
        <input id="f-lon" type="number" step="any" inputmode="decimal" value="${esc(v.lon)}"></div>
    </div>
    <button class="btn small" id="f-here" style="margin-top:10px">
      ◎ Use this device's location</button>
    <label for="f-place">Place label</label>
    <input id="f-place" value="${esc(v.place)}" placeholder="Sirsi, Karnataka, India">
    <div id="tzbox"></div>
    <button class="btn small" id="f-keep" style="margin-top:10px">
      ☆ Save this birthplace to Places</button>
    <p class="hint">Whatever fills these boxes, the coordinates are what
      the chart is cast from — check them against the birthplace you were
      told, not the nearest big city.</p>
    <label for="f-ayan">Ayanamsa</label>
    <select id="f-ayan">
      <option value="raman"${v.ayanamsa === 'raman' ? ' selected' : ''}>Raman</option>
      <option value="lahiri"${v.ayanamsa === 'lahiri' ? ' selected' : ''}>Lahiri</option>
    </select>
    <label for="f-varsha">Varshaphala years (optional)</label>
    <input id="f-varsha" value="${esc(v.varsha_years)}" inputmode="numeric"
           placeholder="2026 2027 2028">
    <p class="hint">Four digits per year, one after another — the spaces
      appear as you type.</p>
    <label for="f-notes">Notes</label>
    <textarea id="f-notes" rows="2">${esc(v.notes)}</textarea>
    <div style="margin-top:18px">
      <button class="btn primary" id="f-save">${rec ? 'Save changes' : 'Save & open'}</button>
      ${rec ? '<button class="btn danger" id="f-del">Delete chart</button>' : ''}
    </div>`);

  renderTz();
  const tzFromCoords = wireCoordTz('#f-lat', '#f-lon');
  wireYears('#f-varsha');
  wireHere('#f-here', '#f-lat', '#f-lon');
  wireSearch((hit) => {
    $('#f-lat').value = hit.lat;
    $('#f-lon').value = hit.lon;
    if (hit.tz) setTz(hit.tz, 'index');
    if (!$('#f-place').value.trim()) $('#f-place').value = hit.label;
    toast(`Filled from ${hit.label}`);
  });

  const savedPicker = $('#f-saved');
  if (savedPicker) {
    savedPicker.onchange = () => {
      const p = state.places.find((x) => String(x.id) === savedPicker.value);
      if (!p) return;
      $('#f-lat').value = p.lat;
      $('#f-lon').value = p.lon;
      $('#f-place').value = p.name;
      if (p.tz) setTz(p.tz, 'place');
      else tzFromCoords();          // no zone stored: look it up
      toast(`Filled from ${p.name}`);
    };
  }

  $('#f-keep').onclick = async () => {
    const body = { name: $('#f-place').value.trim(), lat: $('#f-lat').value,
                   lon: $('#f-lon').value, tz: tzValue(), notes: '' };
    if (!body.name) return toast('Give the place a label first', true);
    try {
      await api('/api/places', { method: 'POST', body: JSON.stringify(body) });
      state.places = [];
      await ensurePlaces(true);
      toast(`Saved ${body.name} to Places`);
    } catch (err) {
      toast(err.message, true);
    }
  };

  $('#f-save').onclick = async () => {
    const body = {
      name: $('#f-name').value, birth_date: $('#f-date').value,
      birth_time: $('#f-time').value, tz: tzValue(),
      lat: $('#f-lat').value, lon: $('#f-lon').value,
      place: $('#f-place').value, ayanamsa: $('#f-ayan').value,
      varsha_years: $('#f-varsha').value, notes: $('#f-notes').value
    };
    busy(true, 'Casting the chart…');
    try {
      const out = rec
        ? await api('/api/charts/' + rec.id, { method: 'PUT', body: JSON.stringify(body) })
        : await api('/api/charts', { method: 'POST', body: JSON.stringify(body) });
      toast('Saved');
      go('/chart/' + out.chart.id);
    } catch (err) {
      // The server resolves a missing zone from the coordinates too; if
      // it could not, put the field in front of the user rather than
      // leaving them to guess what "timezone" meant.
      if (/timezone/i.test(err.message)) {
        state.tz.failed = 'not found for those coordinates';
        renderTz();
      }
      toast(err.message, true);
    } finally {
      busy(false);
    }
  };

  if (rec) {
    $('#f-del').onclick = async () => {
      if (!confirm(`Delete ${rec.name}? This cannot be undone.`)) return;
      await api('/api/charts/' + rec.id, { method: 'DELETE' });
      toast('Deleted');
      go('/');
    };
  }
}

/* --------------------------------------------------------------- chart */
const TABS = [
  ['snapshot', '✶', 'Snapshot'],
  ['charts', '◈', 'Charts'],
  ['dasha', '↻', 'Dasha'],
  ['strength', '▤', 'Strength'],
  ['shani', '♄', 'Shani'],
  ['report', '⤓', 'Report']
];

async function chart(id, asof) {
  setTitle('Loading…');
  busy(true, 'Computing the chart…');
  try {
    const q = asof ? '?asof=' + encodeURIComponent(asof) : '';
    state.summary = await api(`/api/charts/${id}/summary${q}`);
  } finally {
    busy(false);
  }
  const s = state.summary;
  setTitle(s.identity.name);

  const action = $('#bar-action');
  action.hidden = false;
  action.textContent = '✎';
  action.setAttribute('aria-label', 'Edit chart');
  action.onclick = () => go(`/chart/${id}/edit`);

  const tabbar = $('#tabbar');
  tabbar.hidden = false;
  view.classList.add('has-tabs');
  tabbar.innerHTML = TABS.map(([key, glyph, label]) =>
    `<button data-tab="${key}" class="${state.tab === key ? 'on' : ''}">
       <span class="g">${glyph}</span>${esc(label)}</button>`).join('');
  tabbar.querySelectorAll('button').forEach((b) => {
    b.onclick = () => {
      state.tab = b.dataset.tab;
      tabbar.querySelectorAll('button').forEach((x) => x.classList.toggle('on', x === b));
      renderTab();
      view.scrollTop = 0;
    };
  });
  renderTab();
}

function renderTab() {
  const s = state.summary;
  const fn = { snapshot: tabSnapshot, charts: tabCharts, dasha: tabDasha,
               strength: tabStrength, shani: tabShani, report: tabReport };
  view.innerHTML = (fn[state.tab] || tabSnapshot)(s);
  if (state.tab === 'charts') wireDiagrams();
  if (state.tab === 'dasha') wireWeek(s);
  if (state.tab === 'report') wireReport(s);
}

function tabSnapshot(s) {
  const i = s.identity;
  const flags = []
    .concat(s.sandhi.length ? [`<span class="chip warn">Sandhi: ${esc(s.sandhi.join(', '))}</span>`] : [])
    .concat(s.combust.length ? [`<span class="chip warn">Combust: ${esc(s.combust.join(', '))}</span>`] : [])
    .concat(s.navamsa.vargottama.length ? [`<span class="chip good">Vargottama: ${esc(s.navamsa.vargottama.join(', '))}</span>`] : []);

  return card(i.name, `
      <p class="muted mono">${esc(i.when)} · ${esc(i.tz)}</p>
      <p class="muted">${esc(i.place || '')} <span class="mono">(${i.lat.toFixed(4)}, ${i.lon.toFixed(4)})</span></p>
      <p><span class="chip gold">Lagna ${esc(i.lagna)} ${i.lagna_deg}°</span>
         <span class="chip gold">Rashi ${esc(i.rashi)}</span>
         <span class="chip">${esc(i.nakshatra)} pada ${i.pada}</span>
         <span class="chip">${esc(i.ayanamsa)} ${i.ayanamsa_deg}°</span>
         <span class="chip">Age ${i.age}</span></p>
      ${flags.length ? `<p>${flags.join(' ')}</p>` : ''}`)
    + card('Input verification', kv(s.verification) + hint(s.guidance.verification))
    + card('Panchanga at birth', kv(s.panchanga.rows) + hint(s.guidance.panchanga)
        + '<h3>Avakahada</h3>' + kv(s.panchanga.avakahada) + hint(s.guidance.avakahada))
    + card('Yogas & combinations', (s.yogas.length ? s.yogas.map((y) =>
        `<p><b style="color:var(--gold)">${esc(y.name)}.</b> ${esc(y.detail)}</p>`).join('')
        : '<p class="muted">No classical yoga from the tested set is formed.</p>')
        + hint(s.guidance.yogas));
}

function tabCharts(s) {
  const d = s.diagrams;
  const which = state.diagram;
  const svg = which === 'north' ? d.north : (which === 'south' ? d.south : d.navamsa);
  const label = { north: 'North Indian (houses fixed)',
                  south: 'South Indian (signs fixed)',
                  navamsa: 'Navamsa D-9 (South Indian)' }[which];
  return card('Chart diagrams', `
      <div class="seg" id="segd">
        <button data-d="north" class="${which === 'north' ? 'on' : ''}">North</button>
        <button data-d="south" class="${which === 'south' ? 'on' : ''}">South</button>
        <button data-d="navamsa" class="${which === 'navamsa' ? 'on' : ''}">D-9</button>
      </div>
      <div class="diagram">${svg}<p>${esc(label)}</p></div>
      ${hint(s.guidance.diagrams)}`)
    + card('Graha positions', table(
        ['Graha', 'Rashi', 'Deg', 'Nakshatra', 'Pada', 'H', 'Dignity'],
        s.positions.map((p) => [p.body + (p.retro ? ' (R)' : ''), p.sign,
          p.deg.toFixed(2), p.nakshatra, p.pada, p.house, p.dignity]),
        [2, 4, 5]) + hint(s.guidance.positions))
    + card('Houses, occupants & drishti', `
        <p class="small muted">Mutual aspects: ${s.aspects.mutual.length
          ? s.aspects.mutual.map((p) => esc(p[0] + ' ↔ ' + p[1])).join('; ')
          : 'none'}</p>`
        + table(['H', 'Sign', 'Occupants', 'Aspected by'],
            s.aspects.houses.map((h) => [h.house, h.sign,
              h.occupants.join(', ') || '—', h.aspected_by.join(', ') || '—']))
        + hint(s.guidance.aspects))
    + drishtiCard(s)
    + card('Bhav Chalit', (s.bhav.shifts.length
        ? `<p class="small">House shifts vs whole sign: ` + s.bhav.shifts.map((x) =>
            `${esc(x.planet)} ${x.whole_sign}→${x.chalit}`).join(', ') + '</p>'
        : '<p class="small muted">No planet shifts house between the two systems.</p>')
        + `<details><summary>Bhava spans</summary>${table(s.bhav.table[0], s.bhav.table.slice(1))}</details>`
        + hint(s.guidance.bhav));
}

const TONE_CLASS = { supportive: 'good', mixed: '', testing: 'bad' };

/* One drishti per paragraph, grouped under the graha casting it and
   folded away: a chart casts a dozen-odd aspects, which is a page of
   prose on a phone unless the reader opens the graha they came for. */
function drishtiCard(s) {
  const rs = s.aspects.readings;
  const un = s.aspects.unaspected;
  const label = (r) => (r.target_is_lagna ? 'Lagna' : r.to);
  const groups = [];
  rs.forEach((r) => {
    const last = groups[groups.length - 1];
    if (last && last.from === r.from) last.items.push(r);
    else groups.push({ from: r.from, items: [r] });
  });
  const body = groups.map((g) => `
    <details>
      <summary>${esc(g.from)} → ${esc(g.items.map(label).join(', '))}</summary>
      ${g.items.map((r) => `
        <p class="small muted">${esc(label(r))} · ${esc(r.drishti)} aspect ·
           house ${r.house} ${esc(r.sign)}
           <span class="chip ${TONE_CLASS[r.tone]}">${esc(r.tone)}</span>${
             r.mutual ? '<span class="chip">mutual</span>' : ''}</p>
        <p>${esc(r.text)}</p>`).join('')}
    </details>`).join('');

  return card('What each aspect implies', (body
      || '<p class="small muted">No graha aspects another graha or the'
         + ' Lagna in this chart.</p>')
    + (un.length ? `<p class="small muted">Unaspected: ${esc(un.join(', '))}
        — no drishti reaches ${un.length === 1 ? 'it' : 'them'}, which the
        classics read as unsupervised rather than free.</p>` : '')
    + hint(s.guidance.drishti));
}

function wireDiagrams() {
  view.querySelectorAll('#segd button').forEach((b) => {
    b.onclick = () => { state.diagram = b.dataset.d; renderTab(); };
  });
}

function periodCard(p) {
  return `<div class="period">
    <div class="lvl">${esc(p.level)}</div>
    <div class="nm">${esc(p.label)}</div>
    <div class="dt">${esc(p.from)} → ${esc(p.to)}</div>
    ${p.current ? `<div class="progress"><i style="width:${
      Math.round((p.progress || 0) * 100)}%"></i></div>` : ''}
  </div>`;
}

const GRADE_CLASS = { favourable: 'good', quiet: '', testing: 'bad' };

/* The week reads as a horoscope column, so it opens the tab - but it is
   the most volatile thing in the report, so it stays folded until asked
   for. */
function weekCard(w, guide) {
  /* The day table stays narrow enough to read on a phone; anything a
     column cannot hold goes in the notes underneath it. */
  const days = w.days.map((d) => `
    <tr class="${d.when}">
      <td>${esc(d.day.slice(0, 3))} ${esc(d.date.slice(0, 2))}</td>
      <td>${esc(d.moon_sign.slice(0, 3))}</td>
      <td class="num">${d.from_moon}</td>
      <td><span class="chip ${GRADE_CLASS[d.grade]}">${esc(d.grade)}</span></td>
    </tr>`).join('');
  /* Only the days the grade column cannot explain by itself. */
  const dayNotes = w.days.filter((d) => d.flags.length || d.grade === 'testing')
    .map((d) => `<li><b>${esc(d.day.slice(0, 3))} ${esc(d.date)}</b> — ${
      esc(d.note)}</li>`).join('');
  const transits = table(
    ['Graha', 'Sign', 'From Moon', 'SAV', 'Reading'],
    w.transits.map((t) => [t.body + (t.retro ? ' (R)' : ''), t.sign,
      t.from_moon, t.sav,
      t.grade + (t.ingress ? ` · ${t.ingress}` : '')]), [2, 3]);
  const list = (items) => `<ul class="week-list">${
    items.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>`;

  return card('This week', `
    <details id="week"${state.weekOpen ? ' open' : ''}>
      <summary>${esc(w.label)}${w.current ? ' · current week' : ''}</summary>
      <div class="row" style="margin:8px 0">
        <button class="btn small" data-week="${esc(w.prev)}">‹ Previous</button>
        <button class="btn small" data-week="${esc(w.next)}">Next week ›</button>
      </div>
      <p>${esc(w.headline)}</p>
      <p class="small muted">${esc(w.dasha.text)}</p>
      ${w.dasha.changes.map((c) => `<p class="hint">${esc(c.date)}: ${
        esc(c.what)}</p>`).join('')}
      <h3>Day by day</h3>
      <div class="scroll-x"><table class="week-days">
        <tr><th>Day</th><th>Moon</th><th class="num">From Moon</th>
            <th>Grade</th></tr>${days}</table></div>
      <ul class="week-list">${dayNotes}</ul>
      <h3>What to do with it</h3>${list(w.suggestions)}
      <h3>Lean into</h3>${list(w.themes)}
      <h3>Hold lightly</h3>${list(w.cautions)}
      <h3>Transits this week</h3>${transits}
      ${hint(guide)}
    </details>`);
}

/* Stepping a week re-asks the server for that as-of date - so the fold
   state has to survive the re-render, or every step would close it. */
function wireWeek(s) {
  const box = $('#week');
  if (!box) return;
  box.ontoggle = () => { state.weekOpen = box.open; };
  box.querySelectorAll('[data-week]').forEach((b) => {
    b.onclick = () => chart(s.chart.id, b.dataset.week);
  });
}

function tabDasha(s) {
  const dn = s.dasha_now;
  const timeline = s.mahadashas.map((m) => `
    <details${m.current ? ' open' : ''}>
      <summary>${esc(m.lord)} · ${esc(m.from)} → ${esc(m.to)}${m.current ? ' · running' : ''}</summary>
      ${m.current ? `<div class="progress"><i style="width:${Math.round(m.progress * 100)}%"></i></div>` : ''}
      ${table(['Antardasha', 'From', 'To'], m.antardashas.map((a) =>
        [`${a.lord}-${a.sub}`, a.from, a.to]))}
    </details>`).join('');

  const eras = s.mahadasha_guidance.map((g) => {
    const meta = [`House ${g.house}`, g.sign]
      .concat(g.dignity && g.dignity !== '-' ? [g.dignity] : [])
      .concat(g.score ? [`Vimshopaka ${g.score}/20`] : []);
    return `
    <details${g.status === 'running' ? ' open' : ''}>
      <summary>${esc(g.lord)} · ${esc(g.from)} → ${esc(g.to)}${
        g.status === 'running' ? ' · running' : ''}</summary>
      <p class="small muted">${esc(meta.join(' · '))}</p>
      <p class="small muted">${esc(g.timing)}</p>
      <p>${esc(g.text)}</p>
    </details>`;
  }).join('');

  const bullets = (items) => `<ul class="week-list">${
    items.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>`;
  const varsha = s.varsha.length ? card('Tajika varshaphala',
    s.varsha.map((v) => `
      <h3>${v.year} · age ${v.age}</h3>
      <p class="small muted mono">Pravesh ${esc(v.pravesh)} · Lagna ${esc(v.lagna)}</p>
      <p class="small">Muntha in ${esc(v.muntha_sign)} — house ${v.muntha_house}
         (${esc(v.grade)}), lord ${esc(v.muntha_lord)}</p>
      <p>${esc(v.outlook.text)}</p>
      <h3>The year's themes</h3>${bullets(v.outlook.themes)}
      <h3>Suggestions</h3>${bullets(v.outlook.suggestions)}
      <div class="diagram">${v.north}</div>
      <details><summary>Mudda dasha — month by month</summary>
        ${table(['Lord', 'From', 'To', 'Stretch'], v.outlook.months.map(
          (m) => [m.lord, m.from, m.to, m.strength]))}
        ${bullets(v.outlook.months.filter((m) => m.days >= 3)
          .map((m) => `${m.from} – ${m.to}: ${m.note}`))}
      </details>`).join('')
    + hint(s.guidance.varshaphal)) : '';

  return weekCard(s.week, s.guidance.week)
    + card(`Dasha as of ${esc(s.asof)}`,
      dn.running.map(periodCard).join('')
      + dn.notes.map((n) => `<p class="hint">${esc(n)}</p>`).join('')
      + '<h3>Coming up</h3>' + dn.next.map(periodCard).join('')
      + hint(s.guidance.dashanow))
    + card('Navigation guidance', dn.guidance.map((g) => `
        <h3>${esc(g.role)}: ${esc(g.planet)}</h3>
        <p class="small muted">House ${g.house} · ${esc(g.sign)} · ${esc(g.dignity)}${
          g.score ? ` · Vimshopaka ${g.score}/20` : ''}</p>
        <p>${esc(g.text)}</p>`).join(''))
    + card('Vimshottari timeline', timeline + hint(s.guidance.dasha))
    + card('Navigating each Mahadasha', eras + hint(s.guidance.dashatimeline))
    + varsha;
}

function tabStrength(s) {
  const av = s.ashtakavarga;
  const savBars = bars(av.houses.map((h) => ({
    label: `H${h.house} ${h.sign.slice(0, 3)}`, value: h.sav })), 16, 42, 24, 30);
  const vim = Object.entries(s.navamsa.vimshopaka)
    .sort((a, b) => b[1] - a[1])
    .map(([p, v]) => ({ label: p, value: v }));

  return card('Sarvashtakavarga', savBars
      + `<p class="small muted">30 bindus or more is strong ground for a
         transit; 24 or fewer is thin.</p>`
      + `<p class="small muted">Total ${av.sav.reduce((a, b) => a + b, 0)} bindus
         (the classical checksum is 337).</p>`
      + `<details><summary>Bhinnashtakavarga per planet</summary>${table(
          ['Graha'].concat(av.signs.map((x) => x.slice(0, 3))),
          Object.entries(av.bav).map(([p, vals]) => [p].concat(vals)))}</details>`
      + hint(s.guidance.ashtakavarga))
    + card('Vimshopaka Bala', bars(vim, 0, 20, 10, 15)
      + (s.navamsa.vargottama.length
        ? `<p class="small">Vargottama: ${esc(s.navamsa.vargottama.join(', '))}</p>` : '')
      + `<details><summary>Shodashavarga table</summary>${table(
          s.navamsa.shodashavarga[0], s.navamsa.shodashavarga.slice(1))}</details>`
      + hint(s.guidance.shodashavarga))
    + card('Navamsa D-9 positions', table(
        ['Graha', 'Rashi', 'Deg', 'Nakshatra', 'H'],
        s.navamsa.positions.map((p) => [p.body, p.sign, p.deg.toFixed(2),
          p.nakshatra, p.house]), [2]))
    + card('Panchadha Maitri', table(s.maitri[0], s.maitri.slice(1))
      + hint(s.guidance.maitri))
    + card('Avasthas', table(s.avastha[0], s.avastha.slice(1))
      + hint(s.guidance.avasthas));
}

function tabShani(s) {
  const sd = s.sadesati;
  const gradeChip = { mild: 'good', moderate: 'warn', demanding: 'bad' }[sd.grade] || '';
  const span = (x, title) => x ? `
    <h3>${esc(title)}</h3>
    <p class="mono muted small">${esc(x.from)} → ${esc(x.to)} · Saturn in ${esc(x.sign)}</p>
    <p><b style="color:var(--gold)">${esc(x.phase)}</b></p>
    <p class="small">${esc(x.impact)}</p>
    ${x.murti !== '-' ? `<p class="small muted">Murti at ingress: ${esc(x.murti)} (${esc(x.murti_grade)})</p>` : ''}`
    : `<h3>${esc(title)}</h3><p class="muted small">None found in the computed window.</p>`;

  return card('How Sade Sati tends to run for this chart',
      `<p><span class="chip ${gradeChip}">${esc(sd.grade)}</span></p>`
      + kv(sd.factors.map((f) => [f.factor, f.finding]))
      + hint(s.guidance.sadesati))
    + card('Current & next', span(sd.active, 'Active now') + span(sd.next, 'Next phase'))
    + card('Navigation', `<p class="small">${esc(sd.navigation)}</p>`)
    + card('Lifetime table', table(['From', 'To', 'Saturn in', 'Phase', 'Murti'],
        sd.lifetime.map((r) => [r.from, r.to, r.sign, r.phase, r.murti])));
}

function tabReport(s) {
  const id = s.chart.id;
  return card('Download reports', `
      <label for="r-asof">As-of date (drives “Dasha now” and Sade Sati)</label>
      <input id="r-asof" type="date" value="${esc(s.asof)}">
      <label for="r-varsha">Varshaphala years for the report</label>
      <input id="r-varsha" value="${esc(s.chart.varsha_years
             || s.varsha.map((v) => v.year).join(' '))}"
             inputmode="numeric" placeholder="2026 2027">
      <p class="hint">A chart that names no years gets this year and the
         next; type your own to override.</p>
      <button class="btn small" id="r-apply" style="margin:10px 0 16px">
        Recompute this view</button>
      <button class="btn primary" id="r-pdf">⤓ PDF report</button>
      ${inApp() ? '<button class="btn" id="r-share">⇪ Share PDF report</button>' : ''}
      <button class="btn" id="r-html">⤓ HTML report (single file)</button>
      <div class="row" style="margin-top:10px">
        <button class="btn small" id="r-json">JSON</button>
        <button class="btn small" id="r-csv">Positions CSV</button>
        <button class="btn small" id="r-dasha">Dasha CSV</button>
      </div>
      <p class="hint">The PDF is generated by the same code the command line
        uses, so a report downloaded here is byte-for-byte what
        kundali-report would write. Full reports with several varsha years
        take a few seconds.</p>`)
    + card('This chart', kv([
        ['Saved as', s.chart.name], ['Birth', `${s.chart.birth_date} ${s.chart.birth_time}`],
        ['Timezone', s.chart.tz], ['Place', s.chart.place || '—'],
        ['Coordinates', `${(+s.chart.lat).toFixed(4)}, ${(+s.chart.lon).toFixed(4)}`],
        ['Ayanamsa', s.chart.ayanamsa],
        ['Notes', s.chart.notes || '—']]) + `
      <button class="btn small" id="r-edit" style="margin-top:12px">Edit details</button>`)
    + card('Reading it', hint(s.guidance.closing));
}

function wireReport(s) {
  const id = s.chart.id;
  wireYears('#r-varsha');
  const qs = () => {
    const asof = $('#r-asof').value;
    const varsha = $('#r-varsha').value.trim();
    const p = new URLSearchParams();
    if (asof) p.set('asof', asof);
    p.set('varsha', varsha);
    return '?' + p.toString();
  };
  $('#r-apply').onclick = () => chart(id, $('#r-asof').value);
  $('#r-pdf').onclick = () => download(`/api/charts/${id}/report.pdf` + qs(),
    'kundali.pdf', 'Rendering the PDF…');
  $('#r-html').onclick = () => download(`/api/charts/${id}/report.html` + qs(),
    'kundali.html', 'Rendering the HTML report…');
  if ($('#r-share')) {
    $('#r-share').onclick = () => shareFile(`/api/charts/${id}/report.pdf` + qs(),
      'kundali.pdf', 'Rendering the PDF…', s.chart.name + ' - Janma Kundali');
  }
  $('#r-json').onclick = () => download(`/api/charts/${id}/export.json` + qs(), 'kundali.json');
  $('#r-csv').onclick = () => download(`/api/charts/${id}/positions.csv`, 'positions.csv');
  $('#r-dasha').onclick = () => download(`/api/charts/${id}/dasha.csv`, 'dasha.csv');
  $('#r-edit').onclick = () => go(`/chart/${id}/edit`);
}

/* ---------------------------------------------------------------- sync */
/* Two Janma Kundalis kept holding the same charts and places. The server
   does all of it (peersync.py); this is where one is pointed at the
   other, where it says how that is going, and where a record changed on
   both is asked about. Same-origin fetches and nothing else, so it is
   the same in a browser, the installed PWA and the Android app. */
const SYNC_POLL = 15000;
const SYNC_SLOT = '<div id="sync-notice"></div>';

/* null where the status cannot be read at all - offline, or a server
   from before syncing - and then nothing about sync is shown. */
async function syncStatus() {
  try {
    state.sync = await api('/api/sync');
  } catch (e) {
    state.sync = null;
  }
  return state.sync;
}

/* Render now, then keep the view current for as long as it is the view:
   the other instance changes things without this page doing anything. */
async function watchSync(first, render) {
  const mine = state.routeSeq;
  render(await first);
  const again = async () => {
    if (mine !== state.routeSeq) return;
    if (!document.hidden) {
      const st = await syncStatus();
      if (mine !== state.routeSeq) return;
      render(st);
    }
    setTimeout(again, SYNC_POLL);
  };
  setTimeout(again, SYNC_POLL);
}

const peerLabel = (st) => (st && st.peer_name) || 'the other Janma Kundali';

function ago(iso) {
  const secs = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 1000));
  if (secs < 10) return 'just now';
  if (secs < 90) return `${secs} seconds ago`;
  if (secs < 5400) return `${Math.round(secs / 60)} minutes ago`;
  if (secs < 129600) return `${Math.round(secs / 3600)} hours ago`;
  return `${Math.round(secs / 86400)} days ago`;
}

/* On the lists, because the question is asked of whoever opens the app
   next, not of whoever happens to look under Data & backup. In the
   scrolling pane, at its top - never anchored to the shell. */
function renderSyncNotice(st) {
  const slot = $('#sync-notice');
  if (!slot) return;
  const n = st ? st.conflicts.length : 0;
  slot.innerHTML = n ? `<button class="notice" id="sync-notice-go">
    ${n === 1 ? 'A change was' : `${n} changes were`} made here and on
    ${esc(peerLabel(st))} while they were apart.
    <b>Choose which to keep ›</b></button>` : '';
  if (n) $('#sync-notice-go').onclick = () => go('/data');
}

/* The rows worth showing: where both sides still have the record, only
   what differs; where one deleted it, what the other still says. */
function conflictRows(c) {
  const a = c.mine || {}, b = c.theirs || {};
  const labels = Object.keys(c.mine || c.theirs || {});
  if (c.mine && c.theirs) return labels.filter((k) => a[k] !== b[k]);
  return labels.filter((k) => (a[k] || b[k] || '') !== '');
}

function conflictCard(c, i, other) {
  const what = !c.mine
    ? `Deleted here, and changed on ${other} before the two were next in touch.`
    : !c.theirs
      ? `Changed here, and deleted on ${other} before the two were next in touch.`
      : `Changed here and on ${other} before the two were next in touch.`;
  const cell = (side, k) => side
    ? (side[k] === '' ? '<span class="muted">(empty)</span>' : esc(side[k]))
    : '<span class="muted">(deleted)</span>';
  return `<section class="card conflict">
    <h2>Which one is right?<span class="chip warn">${esc(c.kind)}</span></h2>
    <p><b>${esc(c.label)}</b></p>
    <p class="small muted">${esc(what)} Nothing has been overwritten.</p>
    <div class="scroll-x"><table class="cmp">
      <tr><th></th><th>Here</th><th>${esc(other)}</th></tr>
      ${conflictRows(c).map((k) => `<tr><td>${esc(k)}</td>
        <td>${cell(c.mine, k)}</td><td>${cell(c.theirs, k)}</td></tr>`).join('')}
    </table></div>
    <div class="row" style="margin-top:12px">
      <button class="btn small" data-keep="theirs" data-i="${i}">${
        c.theirs ? `Keep ${esc(other)}'s` : 'Delete it'}</button>
      <button class="btn small primary" data-keep="mine" data-i="${i}">${
        c.mine ? 'Keep this one’s' : 'Keep it deleted'}</button>
    </div></section>`;
}

/* The card under Data & backup. Re-rendered from each status the server
   returns - but never under someone's fingers: a poll that lands while
   the address is being typed is dropped. */
function renderSync(st, error) {
  const box = $('#sync-box');
  if (!box) return;
  if (!st) { box.innerHTML = ''; return; }
  const typing = $('#s-address');
  if (!error && typing && (typing.value || document.activeElement === typing)
      && !st.peer && !st.conflicts.length) return;
  const typed = typing ? typing.value : '';

  const other = peerLabel(st);
  const last = st.last_sync_at
    ? `Last synced with ${other} ${ago(st.last_sync_at)}.` : '';
  const shared = `Saved charts and saved places are kept the same on both.
    Each carries on by itself while the other is off, and they catch up
    when it is back.`;
  const pairForm = `
    <label for="s-address">The other Janma Kundali's address</label>
    <input id="s-address" placeholder="raspberrypi.local" autocapitalize="off"
           autocorrect="off" autocomplete="off" spellcheck="false"
           inputmode="url" enterkeyhint="go">
    <p class="hint">A name or an IP address; the port is 8777 unless you
      give one. That one has to be reachable from this one — this one
      does not have to be reachable from it.</p>
    <button class="btn primary" id="s-pair">Sync with it</button>`;

  let body;
  if (st.peer) {
    body = `<p><b>${esc(other)}</b><br>
        <span class="mono small muted">${esc(st.peer)}</span></p>
      <p class="small muted">${esc(last || 'Not synced yet.')} ${shared}</p>
      ${st.last_error ? `<p class="hint warn">${esc(st.last_error)} — it
        will be tried again by itself.</p>` : ''}
      <div class="row">
        <button class="btn small" id="s-stop">Stop syncing</button>
        <button class="btn small primary" id="s-now">Sync now</button>
      </div>`;
  } else if (last && st.called) {
    body = `<p class="small muted">${esc(last)} It calls this one, so there
        is nothing to set here.</p>
      <details><summary>Call it from here instead</summary>${pairForm}</details>`;
  } else {
    body = `<p class="small muted">Keep this Janma Kundali and another —
        one on a Pi and one on a laptop, say — holding the same charts and
        places. Each works by itself while the other is off, and they catch
        up when it is back. Set it on either one; the other needs nothing
        set.</p>${pairForm}`;
  }

  box.innerHTML = st.conflicts.map((c, i) => conflictCard(c, i, other)).join('')
    + card('Sync with another Janma Kundali',
           (error ? `<p class="hint warn">${esc(error)}</p>` : '') + body);
  // A pairing that failed leaves the address there to be corrected.
  if ($('#s-address') && typed) {
    $('#s-address').value = typed;
    const fold = $('#s-address').closest('details');
    if (fold) fold.open = true;
  }

  const run = async (label, path, payload) => {
    busy(true, label);
    try {
      state.sync = await api(path, { method: 'POST',
                                     body: JSON.stringify(payload || {}) });
      state.places = [];              // what is saved may just have changed
      renderSync(state.sync);
    } catch (err) {
      const now = await syncStatus();
      renderSync(now || st, err.message);
    } finally {
      busy(false);
    }
  };
  const pair = () => {
    const address = $('#s-address').value.trim();
    if (!address) return toast('Type the other one’s address first', true);
    run('Syncing…', '/api/sync/pair', { address });
  };
  if ($('#s-pair')) {
    $('#s-pair').onclick = pair;
    $('#s-address').onkeydown = (ev) => {
      if (ev.key === 'Enter') { ev.preventDefault(); pair(); }
    };
  }
  if ($('#s-now')) $('#s-now').onclick = () => run('Syncing…', '/api/sync/run');
  if ($('#s-stop')) {
    $('#s-stop').onclick = () => {
      if (!confirm('Stop syncing? Both keep everything they hold now; '
                   + 'changes made from here on stay where they are made.')) return;
      run('Stopping…', '/api/sync/unpair');
    };
  }
  box.querySelectorAll('[data-keep]').forEach((b) => {
    b.onclick = () => {
      const c = st.conflicts[+b.dataset.i];
      run('Saving your choice…', '/api/sync/resolve',
          { kind: c.kind, key: c.key, keep: b.dataset.keep });
    };
  });
}

/* ---------------------------------------------------------------- data */
async function dataView() {
  setTitle('Data & backup');
  const waiting = syncStatus();
  const health = await api('/api/health');
  state.health = health;
  view.innerHTML = '<div id="sync-box"></div>' + card('Backups', `
      <p class="small muted">Open formats only: a JSON document, per-table
         CSV, or the SQLite file itself. The JSON backup carries charts
         and saved places together.</p>
      <button class="btn" id="d-json">⤓ Everything (JSON)</button>
      <button class="btn" id="d-csv">⤓ All charts (CSV)</button>
      <button class="btn" id="d-places">⤓ All places (CSV)</button>
      <button class="btn" id="d-db">⤓ kundali.sqlite</button>
      <h3>Restore</h3>
      <p class="small muted">Importing a JSON backup merges it in; records
         matching an existing birth identity are updated, not duplicated.</p>
      <input id="d-file" type="file" accept="application/json,.json">`)
    + card('Server', kv([['Database', health.db],
        ['Saved charts', health.charts],
        ['Saved places', health.places],
        ['Place search', health.geocoder || 'off — coordinates by hand'],
        ['Version', 'kundali-report v' + health.version],
        ['Authentication', 'none — keep this on a trusted network']]))
    + card('About', `
      <p class="small"><b style="color:var(--gold)">Janma Kundali</b> —
         Jyotish computation with the Swiss Ephemeris,
         sidereal, whole-sign houses, mean node. The web app, the PDF and
         the HTML report all run the same code.</p>
      <p class="small">Built by <b style="color:var(--gold)">CM Hegday</b>
         · 0x434d<br>
         <a href="https://github.com/chinmay28" target="_blank" rel="noopener">github.com/chinmay28</a>
         · <a href="https://github.com/chinmay28/vedic-astrology" target="_blank" rel="noopener">source</a></p>`)
    + (inApp() ? card('This app', `
      <p class="small muted">Janma Kundali for Android
         ${esc(window.kundaliApp.version || '')}: which server it opens, and
         whether a report opens as soon as it is saved.</p>
      <button class="btn" id="d-app">App settings</button>`)
    /* Already installed, as the Android app: nothing to install. */
    : card('Install on your phone', `
      <p class="small muted">Add this to your home screen and it opens
         full-screen, works offline for charts you have already viewed, and
         keeps using the same server database.</p>
      <button class="btn" id="d-install">Install app</button>
      <p class="small muted" id="d-install-note">On iOS: Share → Add to Home Screen.</p>`));

  watchSync(waiting, renderSync);
  $('#d-json').onclick = () => download('/api/export/charts.json', 'kundali-charts.json');
  $('#d-csv').onclick = () => download('/api/export/charts.csv', 'kundali-charts.csv');
  $('#d-places').onclick = () => download('/api/export/places.csv', 'kundali-places.csv');
  $('#d-db').onclick = () => download('/api/export/kundali.sqlite', 'kundali.sqlite');
  if ($('#d-app')) $('#d-app').onclick = () => window.kundaliApp.openSettings();
  $('#d-file').onchange = async (ev) => {
    const file = ev.target.files[0];
    if (!file) return;
    busy(true, 'Importing…');
    try {
      const out = await api('/api/import',
        { method: 'POST', body: await file.text() });
      state.places = [];
      toast(`Imported: ${out.added} added, ${out.updated} updated`
            + (out.places_added || out.places_updated
               ? `; places ${out.places_added} added, ${out.places_updated} updated`
               : ''));
    } catch (err) {
      toast(err.message, true);
    } finally {
      busy(false);
      ev.target.value = '';
    }
  };
  const btn = $('#d-install');
  if (!btn) return;
  btn.disabled = !state.installer;
  btn.onclick = async () => {
    if (!state.installer) return;
    state.installer.prompt();
    state.installer = null;
    btn.disabled = true;
  };
}

/* --------------------------------------------------- brand & dev badge */
async function showVersion() {
  try {
    const h = await ensureHealth();
    $('#version').textContent = 'v' + h.version;
  } catch (e) { /* offline: leave it blank rather than lie */ }
}

/* Tap the badge for the maker's mark; it clears itself after a beat. */
function wireDevBadge() {
  const flash = $('#dev-flash');
  let timer = null;
  const close = () => { flash.hidden = true; clearTimeout(timer); };
  $('#dev-badge').onclick = () => {
    flash.hidden = false;
    clearTimeout(timer);
    timer = setTimeout(close, 3000);
  };
  flash.onclick = (ev) => {
    if (ev.target.tagName !== 'A') close();     // let the link through
  };
  window.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape' && !flash.hidden) close();
  });
}

/* ---------------------------------------------------------------- boot */
$('#back').onclick = () => history.back();
$('#brand').onclick = () => go('/');
wireDevBadge();
showVersion();
window.addEventListener('hashchange', route);
window.addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault();
  state.installer = e;
  const btn = $('#d-install');
  if (btn) btn.disabled = false;
});
route();

if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => { /* fine */ });
  });
}
