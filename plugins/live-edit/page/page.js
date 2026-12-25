// live-edit inspector page (spec 2.5, 5.9, 6.5 minimal). The key comes from a one-time ticket in the URL fragment and stays in
// sessionStorage; every call is a JSON POST with it. App strings go in as text, never HTML.
'use strict';
const $ = id => document.getElementById(id);
function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
// A file path in a narrow page breaks after a `/`, not inside a name (plan 4 step 7, the 301 and 450 pt check).
function withPathBreaks(node, text) {
  node.replaceChildren();
  String(text).split(/(?<=\/)/).forEach((part, i) => { if (i) node.appendChild(document.createElement('wbr')); node.appendChild(document.createTextNode(part)); });
  return node;
}

// Panel redesign: text with `code` spans shows them as code, never as raw backticks; still text, never HTML.
function richText(node, text) {
  node.replaceChildren();
  String(text == null ? '' : text).split(/(`[^`]*`)/).forEach(part => {
    if (part.length > 1 && part.startsWith('`') && part.endsWith('`')) node.appendChild(el('code', null, part.slice(1, -1)));
    else if (part) node.appendChild(document.createTextNode(part));
  });
  return node;
}
// Icons are drawn here (the page's policy loads no image files): one 16 px grid, 1.5 stroke.
const ICONS = {
  up: 'M8 13V3M3.5 7.5 8 3l4.5 4.5', down: 'M8 3v10M3.5 8.5 8 13l4.5-4.5', more: 'M3.5 8h.01M8 8h.01M12.5 8h.01',
  chev: 'm6 4 4 4-4 4', drag: 'M2.5 8h11M5 5.5 2.5 8 5 10.5M11 5.5 13.5 8 11 10.5', check: 'm3.5 8.5 3 3 6-7', x: 'M4 4l8 8M12 4l-8 8', plus: 'M8 3.5v9M3.5 8h9',
  // Slice 8 step 4 (#21 §2): one glyph per element kind, as frame 13 draws them; a stack laid out in a row gets columns.
  'k-text': 'M3 4.5V3.5h10v1M8 3.5v9M6 12.5h4', 'k-image': 'M4.5 3h7a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2h-7a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM3 11l3.5-3.5L10 11l1.5-1.5L13.5 11',
  'k-stack': 'M3 4.5h10M3 8h10M3 11.5h10', 'k-hstack': 'M4.5 3v10M8 3v10M11.5 3v10', 'k-shape': 'M8 2.5a5.5 5.5 0 1 1 0 11 5.5 5.5 0 1 1 0-11Z',
  'k-control': 'M5.5 5h5a3 3 0 0 1 0 6h-5a3 3 0 0 1 0-6Z', 'k-component': 'M8 2 14 8 8 14 2 8Z',
  'k-view': 'M4.5 2.5h7a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2h-7a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2Z',
  // Slice 8 step 6 (#22 §4): who made an edit line: a pointer for you, a sparkle for Claude.
  // Slice 8 step 11 (frame 11): Details is the header's panel button.
  panel: 'M4.5 3h7A2.5 2.5 0 0 1 14 5.5v5a2.5 2.5 0 0 1-2.5 2.5h-7A2.5 2.5 0 0 1 2 10.5v-5A2.5 2.5 0 0 1 4.5 3ZM9.5 3v10',
  'by-hand': 'M4 2.5l8 4-3.4 1.2L7.4 11Z', 'by-claude': 'M8 2.5l1.4 3.6 3.6 1.4-3.6 1.4L8 12.5 6.6 8.9 3 7.5l3.6-1.4Z',
};
function icon(name, cls) {
  const ns = 'http://www.w3.org/2000/svg', s = document.createElementNS(ns, 'svg');
  s.setAttribute('viewBox', '0 0 16 16'); s.setAttribute('aria-hidden', 'true'); s.setAttribute('class', 'ico' + (cls ? ' ' + cls : ''));
  const p = document.createElementNS(ns, 'path'); p.setAttribute('d', ICONS[name]); s.appendChild(p);
  return s;
}
// Slice 8 step 4 (#21 §2): a view's element kind from its name, by kinds.py's `kind_of` rule on the name lists the helper
// sends once (`/api/state` with `kinds`); test_page_8 checks this against `kind_of` on every name in the lists.
let KINDS = null;
function kindOf(name) {
  if (!KINDS) return null;
  const base = String(name || '').split('<')[0].split('(')[0].trim();
  for (const k of ['text', 'image', 'stack', 'shape', 'control']) if (KINDS[k].includes(base)) return k;
  if (/^\p{Lu}/u.test(base) && !KINDS.other.includes(base)) return 'component';
  return 'view';
}
const ROW_STACKS = ['HStack', 'LazyHStack', 'LazyHGrid', 'GridRow'];
// The glyph is decorative (aria-hidden): the name beside it, and the kind in Inspect, already say it in text.
function kindGlyph(kind, name) {
  if (!kind) return null;
  const base = String(name || '').split('<')[0].split('(')[0].trim();
  const g = icon(kind === 'stack' && ROW_STACKS.includes(base) ? 'k-hstack' : 'k-' + kind, 'kglyph');
  g.dataset.kind = kind;
  return g;
}
function say(text) { const l = $('live'); l.textContent = ''; setTimeout(() => { l.textContent = text; }, 30); }
let toastTimer = null;
function toast(text, cls) {
  const t = $('toast'); t.textContent = text; t.className = 'toast ' + (cls || ''); t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true; }, 4000);
}

let key = null;
try { key = sessionStorage.getItem('liveEditKey'); } catch (e) { /* private mode: the ticket still works once */ }

async function api(path, body) {
  const res = await fetch(path, { method: 'POST', cache: 'no-store',
    headers: { 'Content-Type': 'application/json', 'X-Live-Edit-Key': key || '' }, body: JSON.stringify(body || {}) });
  return res.json();
}

const NO_LINK = 'This page opens from the link Claude gives. Run /swift-live-edit:run in your project, or ask Claude to reopen the panel.';  // final (round 3)
async function redeem() {
  const m = location.hash.match(/t=([A-Za-z0-9_-]+)/);
  history.replaceState(null, '', location.pathname);
  hadLink = !!m || !!key;  // plan 6 step 8: a bare URL never had a link to expire
  if (!m) return;
  const r = await api('/api/redeem', { ticket: m[1] });
  if (r.ok) { key = r.key; try { sessionStorage.setItem('liveEditKey', key); } catch (e) { /* kept in memory */ } }
}

let hadLink = false;
let helper = null, state = null, rowsVersion = -1, lastPid = null, restartedNote = false, fieldsFor = null, drawnFor = null, landed = [];

let lastStatus = '';
function setStatus(text, cls) {
  $('status').textContent = text; $('chipApp').dataset.state = cls || '';
  if (text !== lastStatus) { if (lastStatus) say(text); lastStatus = text; }
}

async function insp(cmd, args) {
  const r = await api('/api/app', { cmd: 'insp ' + cmd, args: args || {} });
  if (r && r.ok && r.n !== undefined) { state = r; render(); }
  return r;
}

function loc(l) { return l.path ? `${l.path.split('/').pop()}:${l.line}:${l.column}` : l.key; }

// Spec 9.10: "first click needed a walk 3 of 20" (plan 4 step 14, §12.4 item 4). A new ⌥-click raises the inspector's `n`;
// a selection that changes while `n` stays is a walk (⌥↑/⌥↓ here or in the app), counted once per click.
const walks = { n: null, key: null, clicks: 0, walked: 0, thisWalked: false };
try { Object.assign(walks, JSON.parse(sessionStorage.getItem('liveEditWalks') || '{}')); } catch (e) { /* in memory only */ }
function countWalks(s) {
  const k = s.selected ? s.selected.key : null;
  if (s.n !== walks.n) {
    if (walks.n !== null && s.n > walks.n) { walks.clicks += s.n - walks.n; walks.thisWalked = false; }
    walks.n = s.n; walks.key = k;
  } else if (k !== walks.key) {
    walks.key = k;
    if (!walks.thisWalked && walks.clicks > 0) { walks.walked += 1; walks.thisWalked = true; }
  }
  try { sessionStorage.setItem('liveEditWalks', JSON.stringify(walks)); } catch (e) { /* in memory only */ }
  $('walkCount').textContent = walks.clicks ? `First click needed a walk ${walks.walked} of ${walks.clicks}` : '';  // Details' folding line
}

// Slice 8 step 3: a folding tile. Its header is a button with aria-expanded and aria-controls; its body is hidden while it's
// folded. Each tile's state is kept for the session, across selections and page reloads, in sessionStorage, keyed by tile (K1).
const folds = {};
try { Object.assign(folds, JSON.parse(sessionStorage.getItem('liveEditFolds') || '{}')); } catch (e) { /* in memory only */ }
function setFold(tile, open) {
  tile.querySelector(':scope > .fold-head').setAttribute('aria-expanded', open ? 'true' : 'false');
  tile.querySelector(':scope > .fold-body').hidden = !open;
  tile.classList.toggle('open', open);
  if (tile.id === 'selMore') $('detailsBtn').setAttribute('aria-expanded', open ? 'true' : 'false');  // step 11: its header button
}
function bindFold(tile, key, openByDefault) {
  tile.dataset.fold = key;
  setFold(tile, key in folds ? !!folds[key] : !!openByDefault);
  const head = tile.querySelector(':scope > .fold-head');
  head.addEventListener('click', () => {
    if (tile.classList.contains('closed')) return;  // nothing under it to open
    const open = head.getAttribute('aria-expanded') !== 'true';
    folds[key] = open; setFold(tile, open);
    try { sessionStorage.setItem('liveEditFolds', JSON.stringify(folds)); } catch (e) { /* in memory only */ }
  });
  return tile;
}

function render() {
  const s = state; if (!s) return;
  const picked = walks.n !== null && s.n > walks.n;  // an ⌥-click in the app since the last look
  countWalks(s);
  $('show').hidden = !!s.windowVisible;
  // Slice 8 step 4 (#21): frame 33's hero. H7's warning, the "Selected" eyebrow, the kind glyph and the name with the view's
  // text, the breadcrumb with ⌥↑/⌥↓, then the file line, which opens the file in Xcode at the line. The rest folds under
  // Details.
  const d = $('detail'); d.replaceChildren(); d.className = 'selname';
  const sel = s.selected;
  $('selMore').hidden = !sel; $('detailsBtn').hidden = !sel; $('selFile').hidden = !(sel && sel.path); $('eyebrow').hidden = !sel;
  $('otherWin').hidden = !s.otherWindow; $('otherWin').textContent = s.otherWindow || '';  // H7
  $('tabInspect').classList.toggle('nothing', !sel);
  if (sel) {
    const h = el('h2', 'vhead');
    // The selection's kind is `/api/props`' `kind` once it has come for this view; until then, the name's.
    const kg = kindGlyph(heroKind.key === sel.key ? heroKind.kind : kindOf(sel.name), sel.name);
    if (kg) h.appendChild(kg);
    h.appendChild(el('span', 'vname', sel.name));
    if (sel.text) h.append(' ', el('span', 'vtext', sel.text));
    d.appendChild(h);
    if (sel.path) {
      withPathBreaks($('selFile'), `${sel.path}:${sel.line}:${sel.column}`);
      $('selFile').title = `Open in Xcode at line ${sel.line}`;  // final (round 7)
    }
    const g = $('selGrid'); g.replaceChildren(); g.className = 'grid';
    const rows = [['Code', sel.excerpt || '']];  // step 17: the rect is the In the app tile's size line now (rule 51)
    if (s.usedAt) rows.push(['Used at', `${s.usedAt.name}  ${loc(s.usedAt)}`]);
    if (s.reason) rows.push(['Picked', s.reason]);
    rows.forEach(([k, v]) => { g.appendChild(el('div', 'k', k)); g.appendChild(el('div', 'v', v)); });
    $('values').textContent = (sel.values || []).join('\n');
  } else {
    d.className = 'selname empty-sel';
    d.textContent = restartedNote ? 'The app restarted, so nothing is selected.' : (s.note || '⌥-click a view in the app.');
    if (!restartedNote && !s.note) {
      const h = el('div', 'emptyhint');
      const k = el('kbd', null, '⌥'); const k2 = el('kbd', null, 'click');
      h.append(k, document.createTextNode(' + '), k2, document.createTextNode(' in the app, or pick a view in Layers.'));
      d.appendChild(h);
    }
    $('values').textContent = '';
  }
  drawCrumbs(sel);
  drawTile();
  if (s.rowsVersion !== rowsVersion) loadLayers(s.rowsVersion);
  else markLayers();
  const keyNow = sel ? sel.key : null;
  if (keyNow !== fieldsFor) {
    const again = keyNow !== null && keyNow === drawnFor;
    // An ⌥-click on another view leaves the field, which never hears it: the app has the keyboard. Any other change can be the
    // app's own (the view went away, or its line moved), so what was being typed isn't written, and that's said.
    if (picked) typed().forEach(applyTyped);
    else if (!again) for (const i of typed()) addLine(rowsChanged(i.value), 'bad');
    fieldsFor = drawnFor = keyNow; outlinedKey = null; if (again) readAgain(sel); else loadFields(sel);
    tellSelection(sel);
  }
  if (outlinedGen !== null && s.generation !== outlinedGen) outlinedKey = null;  // step 18: a reload cleared them in the app
  outlinedGen = s.generation;
  drawAskSel();
}

const heroKind = { key: null, kind: null };
function setHeroKind(sel, kind) {
  heroKind.key = sel.key; heroKind.kind = kind;
  const h = document.querySelector('#detail .vhead');
  if (!h || !state || !state.selected || state.selected.key !== sel.key) return;
  const old = h.querySelector('.kglyph'), g = kindGlyph(kind, sel.name);
  if (old) old.remove();
  if (g) h.insertBefore(g, h.firstChild);
}
$('selFile').addEventListener('click', async () => {
  const sel = state && state.selected;
  if (!sel || !sel.path) return;
  const r = await api('/api/open-in-xcode', { path: sel.path, line: sel.line }).catch(() => null);
  if (r && !r.ok) addLine(r.error, 'bad');  // the helper's words: outside the worktree, or no Xcode
});

async function loadLayers(version) {
  rowsVersion = version;
  const r = await api('/api/app', { cmd: 'insp layers' });
  if (!r.ok) return;
  const L = $('layers'); L.replaceChildren();
  for (const row of r.rows) {
    // A tree you can work from the keyboard: ↑↓ move, Return selects (the selection then shows in Inspect).
    const div = el('div', 'layer');
    div.dataset.key = row.key; div.dataset.id = row.id; div.dataset.indent = row.indent;
    div.setAttribute('role', 'treeitem'); div.setAttribute('aria-level', row.indent + 1); div.tabIndex = -1;
    div.style.paddingLeft = (12 + row.indent * 14) + 'px';  // step 11: frames 13 and 19, 14 px a level
    const g = kindGlyph(kindOf(row.name), row.name);
    if (g) div.appendChild(g);
    div.appendChild(el('span', 'lname', row.name));
    div.appendChild(el('span', 'loc', row.key.split('/').pop()));
    div.addEventListener('click', () => insp('row', { id: row.id }));
    L.appendChild(div);
  }
  markLayers();
  drawCrumbs(state && state.selected);
}

function markLayers() {
  const id = state && state.selected ? state.selected.id : null;
  let cur = null;
  for (const div of $('layers').children) {
    const on = div.dataset.id === id;
    div.classList.toggle('sel', on); div.setAttribute('aria-selected', on ? 'true' : 'false');
    if (on) cur = div;
  }
  const items = [...$('layers').children];
  const focusable = cur || items[0];
  items.forEach(d => { d.tabIndex = d === focusable ? 0 : -1; });
  if (cur && (id !== revealedId || revealNext) && !$('tabLayers').hidden && !$('layers').contains(document.activeElement)) {
    cur.scrollIntoView({ block: 'nearest' }); revealedId = id; revealNext = false;
  }
}
let revealedId = null, revealNext = false;
$('layers').addEventListener('keydown', ev => {
  const items = [...$('layers').children], i = items.indexOf(document.activeElement);
  if (i < 0) return;
  const go = j => { if (j < 0 || j >= items.length) return; ev.preventDefault(); items.forEach(d => { d.tabIndex = -1; }); items[j].tabIndex = 0; items[j].focus(); };
  if (ev.key === 'ArrowDown') go(i + 1);
  else if (ev.key === 'ArrowUp') go(i - 1);
  else if (ev.key === 'Home') go(0);
  else if (ev.key === 'End') go(items.length - 1);
  else if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); insp('row', { id: items[i].dataset.id }); }
});
// The breadcrumb: the selection's ancestors from the layers, nearest last; each one selects that view.
let crumbsSig = '';
function drawCrumbs(sel) {
  const C = $('crumbs');
  const { ids } = sel ? ancestorKeys(sel, 3) : { ids: [] };
  const rows = [...$('layers').children];
  const chain = ids.slice().reverse().map(id => rows.find(d => d.dataset.id === String(id))).filter(Boolean);
  const sig = sel ? JSON.stringify([chain.map(d => [d.dataset.id, d.querySelector('.lname').textContent]), sel.id, sel.name]) : '';
  if (sig === crumbsSig) return;  // unchanged: the buttons (and the focus on one) stay
  crumbsSig = sig;
  const focusedId = C.contains(document.activeElement) ? document.activeElement.dataset.id : null;
  C.replaceChildren();
  // Slice 9 step 5 (#37 Q1): a breadcrumb with no ancestor would only repeat the selection's own name, which the chip above
  // already shows: it is hidden then (a view at the top of Layers, or one whose row isn't in the list).
  C.hidden = !sel || chain.length === 0;
  if (C.hidden) return;
  for (const d of chain) {
    const li = el('li'); const b = el('button', 'crumb', d.querySelector('.lname').textContent); b.type = 'button';
    b.dataset.id = d.dataset.id;
    b.addEventListener('click', () => insp('row', { id: d.dataset.id }));
    li.appendChild(b); C.appendChild(li);
    if (focusedId === d.dataset.id) b.focus();
  }
  const me = el('li', 'here'); me.setAttribute('aria-current', 'true'); me.textContent = sel.name; C.appendChild(me);
}

// ---------------------------------------------------------------------------------------------------- values and edits

// Spec 6.2 / plan 5 step 2: one row per value leaf, by its control. Editable rows first; the rest fold under "Not editable
// here (N)". A pick with nothing editable keeps the selection and offers the nearest editable view (spec 6.7).
const dark = () => matchMedia('(prefers-color-scheme: dark)').matches;
// Swatches show the current appearance: a switch redraws the rows.
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => { if (state && state.selected) readAgain(state.selected); });
function swatch(o) {
  const c = dark() ? o.dark : o.light;
  const sw = el('span', 'swatch'); if (c) sw.style.background = '#' + c.slice(1, 7) + (c.length > 7 ? c.slice(7, 9) : '');
  else sw.classList.add('none');
  return sw;
}
// Slice 9 step 5 (#37 Q2): when a ternary's copies evaluate it both ways, its rows say so, in the origin row's words. The
// mark stays per site (a mark per copy is after v1).
const BRANCH_DIFFERS = 'differs between copies';  // final (round 11)
function branchLine(f) {
  if (!f.branch) return null;
  const b = f.branch, w = el('div', 'branch small');
  const when = f.branch.branch === 'then' ? b.condition : `!(${b.condition})`;
  const m = f.branchMark;  // set by step 6's recorder: 'showing', 'hidden', 'differs' (copies differ), 'unknown'
  if (m === 'showing') return null;  // the row's "on screen" pill already says it
  if (m === 'hidden') w.textContent = `not showing now: it shows when ${when}`;
  else if (m === 'differs') w.textContent = BRANCH_DIFFERS;
  else if (m === 'unknown') w.textContent = "can't tell which one shows";
  else w.textContent = `shows when ${when}`;
  return w;
}
// Slice 8 step 11 (the user: "I don't understand if I have to interact with it"): a ternary is one card in its group. Its title,
// then one line per branch: "when `isToday`", the branch's value (a field, or quiet code with its hint), on screen or not.
// The branch that can't be typed in (a call) leaves "Not editable here" to sit with its twin. Only strings already final.
function branchKey(f) { return f.branch.condition + '|' + (f.family || f.label); }
function branchCard(g, f) {
  const key = branchKey(f);
  let c = [...g.querySelectorAll(':scope > .exprcard')].find(n => n.dataset.key === key);
  if (!c) {
    const name = f.family === 'text' ? 'Text' : f.label;
    c = el('div', 'exprcard'); c.dataset.key = key; c.setAttribute('role', 'group'); c.setAttribute('aria-label', name);
    if (name !== g.dataset.group) c.appendChild(el('div', 'exprhead', name));  // under "Text", a second "Text" says nothing
    g.appendChild(c);
  }
  return c;
}
function toBranchLine(node, f, when) {
  const cond = f.branch.branch === 'else' ? `!(${f.branch.condition})` : f.branch.condition;
  node.classList.add('brow');
  for (const n of node.querySelectorAll(':scope > .context, :scope > .branch')) n.remove();
  const label = node.querySelector(':scope > .flabel');
  const pill = label && label.querySelector('.pill');
  if (label && label.firstChild && label.firstChild.nodeType === 3) {
    const name = [...label.childNodes].filter(n => n.nodeType === 3 || n.nodeName === 'WBR');  // the name, in its humps
    label.insertBefore(richText(el('span', 'when'), fmt(when, { condition: '`' + cond + '`' })), name[0]);
    for (const n of name) n.remove();
  }
  // The branch that is code, not a literal: its text in full, wrapping, instead of a read-only field cut at its width.
  const ro = node.querySelector(':scope > input[readonly]');
  if (ro && f.readOnly) {
    const code = el('code', 'bval');
    ro.value.split(/(?=[.(])/).forEach((part, i) => { if (i) code.appendChild(document.createElement('wbr')); code.append(part); });  // breaks before . and (
    ro.replaceWith(code);
  }
  const ctl = node.querySelector(':scope > .opts') || node.querySelector(':scope > input, :scope > .segments, :scope > .bval');  // chips show a token's value
  if (pill) { pill.classList.add('bstate'); if (ctl) ctl.after(pill); else node.appendChild(pill); }
  for (const i of node.querySelectorAll(':scope > input, :scope > .segments input')) {
    i.setAttribute('aria-label', `${i.getAttribute('aria-label') || f.label}, ${fmt(when, { condition: cond })}`);
  }
  return node;
}
// Value rows sort into an inspector's groups by what they set (the helper sends the label and, for modifiers, its name).
const GROUPS = [
  { name: 'Text', re: /^(text|font|font size|size|weight|line limit|line spacing|tracking|kerning|multiline|text alignment|case)\b/i },
  { name: 'Layout', re: /(padding|frame|width|height|spacing|offset|alignment|position|inset|margin|gap|min|max)/i },
  { name: 'Appearance', re: /(foreground|background|colou?r|tint|fill|stroke|corner|radius|opacity|shadow|border|blur|style)/i },
];
function groupOf(f) {
  const key = `${f.label || ''} ${f.modifier || ''}`;
  if (f.family === 'text') return 'Text';
  const g = GROUPS.find(x => x.re.test(f.label || '')) || GROUPS.find(x => x.re.test(key));
  return g ? g.name : 'Other';
}

// Δ receipts: a value written from this page keeps the helper's own step id and the file that step changed, keyed by the
// row as displayed (a followed row by its call site, an interpolated text by its parent field). A receipt goes when its step
// leaves the session's steps: undone, or committed by Done.
const rev = new Map();
try {
  for (const [k, v] of JSON.parse(sessionStorage.getItem('liveEditRev') || '[]')) if (v && typeof v === 'object' && v.step) rev.set(k, v);
} catch (e) { /* in memory */ }
function revKey(sel, f) {
  const at = f.at ? `${f.at.path}:${f.at.line}:${f.at.column}` : sel.key;
  return `${at}|${f.rowField || f.field}`;
}
function deltaButton(rc) {
  const n = rc.n ?? rc.step;  // slice 9 step 6: the step's number in this run; the id stays the key
  const b = el('button', 'delta', 'Δ' + n); b.type = 'button';
  b.title = `Changed in step ${n}: show it in Changes`; b.setAttribute('aria-label', `Step ${n}: show it in Changes`);  // final (round 10)
  b.addEventListener('click', ev => { ev.stopPropagation(); showChange(rc.file, rc.step); });
  return b;
}
function showChange(file, step) {
  showTab('Changes');
  const find = (tries = 0) => {
    const card = [...document.querySelectorAll('#reviewFiles .rfile')].find(c => c.dataset.file === file);
    if (!card) { if (tries < 10) setTimeout(() => find(tries + 1), 300); return; }
    const head = card.querySelector(':scope > .fold-head');
    if (head && head.getAttribute('aria-expanded') === 'false') head.click();  // slice 8 step 6: a folded file opens
    const line = card.querySelector(`.rline[data-step="${step}"]`) || card;
    line.scrollIntoView({ block: 'nearest' });
    for (const x of [card, line]) { x.classList.remove('flash'); void x.offsetWidth; x.classList.add('flash'); }
  };
  find();
}
// Slice 9 step 10: a row keeps the receipt it replaced (`prev`), so when a step leaves (cleared on revert, or undone) the
// row shows the step before it that is still there, not nothing. At most 20 deep.
function pushRev(k, rc) {
  const prev = rev.get(k);
  if (prev) { rc.prev = prev; let d = 1, c = rc; while (c.prev && d < 20) { c = c.prev; d++; } delete c.prev; }
  rev.set(k, rc);
}
function dropRev(gone) {
  let changed = false;
  for (const [k, v] of [...rev]) {
    let c = v;
    while (c && gone(c.step)) c = c.prev;
    if (c === v) continue;
    changed = true;
    if (c) rev.set(k, c); else rev.delete(k);
  }
  return changed;
}
function saveRev() { try { sessionStorage.setItem('liveEditRev', JSON.stringify([...rev])); } catch (e) { /* in memory */ } }
let changesTotal = 0;

// Panel redesign: a row is label · control · ⋯. The value and its choices stay in view; requests to Claude and the rarer
// actions go in the row's ⋯ menu; what the last write did shows under the row, not at the bottom of the page.
// Slice 8 step 5 (#18): the same items in a popover under the ⋯. While it's open, bare digits 1–6 pick the shown items (each
// shows its digit on the right), ↑↓ move between them, Return picks, and Esc closes it and returns focus to the ⋯. No ⌘ key:
// ⌘-digits switch tabs in the Browser pane.
const menuItems = box => [...box.querySelectorAll('.menu button')].filter(b => !b.hidden);
function rowMenu(row) {
  let box = null, sum = null;
  return {
    add(text, fn, cls) {
      if (!box) {
        box = el('details', 'rowmenu');
        sum = el('summary'); sum.setAttribute('aria-label', `More for ${row.dataset.label || 'this value'}`); sum.title = 'More';
        sum.appendChild(icon('more'));
        box.appendChild(sum); box.appendChild(el('div', 'menu'));
        row.appendChild(box);
        // The shown items, numbered 1–6 when it opens and again on each key (an item can show while it's open).
        const number = () => {
          for (const b of box.querySelectorAll('.menu button')) { delete b.dataset.key; b.removeAttribute('aria-keyshortcuts'); }
          const items = menuItems(box);
          items.slice(0, 6).forEach((b, i) => { b.dataset.key = String(i + 1); b.setAttribute('aria-keyshortcuts', String(i + 1)); });
          return items;
        };
        box.addEventListener('toggle', () => { if (box.open) number(); });
        box.addEventListener('keydown', ev => {
          if (!box.open || ev.metaKey || ev.ctrlKey || ev.altKey) return;
          const items = number();
          if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); box.open = false; sum.focus(); return; }
          if (/^[1-6]$/.test(ev.key)) {
            const b = items[Number(ev.key) - 1];
            if (b) { ev.preventDefault(); b.click(); }
            return;
          }
          if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
            ev.preventDefault();
            const i = items.indexOf(document.activeElement), n = items.length;
            if (n) items[ev.key === 'ArrowDown' ? (i + 1) % n : (i <= 0 ? n - 1 : i - 1)].focus();
          }
        });
      }
      // A trailing "(…)" (as in "Only this use… (needs a rebuild)") is set quieter; the words stay the same.
      const b = el('button', cls || null), words = el('span', 'mtext'); b.type = 'button';
      const m = /^(.*\S)( \([^()]*\))$/.exec(text);
      if (m) words.append(m[1], el('span', 'aside', m[2])); else words.textContent = text;
      b.appendChild(words);
      if (cls === 'onlyuse') b.hidden = true;  // slice 7 step 10b: hidden until the count, next to other items too
      b.addEventListener('click', () => {
        fn(row); box.open = false;
        for (const i of row.querySelectorAll('input')) applyTyped(i);  // the item leaves the field (Reset has cleared it)
      });
      box.querySelector('.menu').appendChild(b);
      // A menu holding only "Only this use…" stays hidden until the place count shows the view is used more than once.
      box.classList.toggle('onlyuse', [...box.querySelectorAll('.menu button')].every(x => x.classList.contains('onlyuse')));
      if (box.classList.contains('onlyuse')) box.hidden = true; else box.hidden = false;
      return b;
    },
  };
}
document.addEventListener('click', ev => {  // one open menu at a time; a click elsewhere closes it
  for (const m of document.querySelectorAll('details.rowmenu[open]')) if (!m.contains(ev.target)) m.open = false;
});
function fieldRow(sel, f) {
  const row = el('div', 'field ctl-' + (f.control || 'text') + (f.readOnly ? ' ro' : ''));
  row.dataset.label = f.label; row.dataset.field = f.field;
  const label = humps(el('label', 'flabel'), f.label);
  label.addEventListener('click', ev => ev.preventDefault());  // a label's click goes on to the button in it: the Δ, after a drag too
  row.appendChild(label);
  const menu = rowMenu(row);
  // Slice 7 step 7: Reset, a property row's Ask Claude…, the other places. Added once the control is in, so Tab reaches
  // the field before its ⋯, as on every other row (step 10b's keyboard check).
  const extras = () => { for (const [text, fn] of f.menuExtra || []) menu.add(text, fn); };
  // Step 10 finding: the branch marks were small print under the field and the user couldn't find them. A ternary's row now
  // says it in its label, at a glance: on screen / not on screen / can't tell.
  if (f.branch) {
    const m = f.branchMark, tag = el('span', 'pill ' + (m === 'showing' ? 'on' : m === 'hidden' ? 'off' : 'unknown'),
      m === 'showing' ? 'on screen' : m === 'hidden' ? 'not on screen' : m === 'differs' ? BRANCH_DIFFERS : "can't tell");
    label.appendChild(tag);
  }
  // Spec 6.6: one header per ternary ("Text · expression `isToday ? … : …`"), then one field per branch; arithmetic shows
  // its expression and result (step 6).
  const header = f.branch ? `${f.family === 'text' ? 'Text' : f.label} · expression \`${f.branch.condition} ? … : …\``
    : f.arithmetic ? `${f.label} · \`${f.arithmetic.expression}\`` + (f.result != null ? ` = ${f.result}` : '') : null;
  if (header && header !== fieldRow.lastHeader) {
    const ctx = richText(el('div', 'context small'), header);
    row.insertBefore(ctx, label);
  }
  fieldRow.lastHeader = header;
  const mark = rev.get(revKey(sel, f));
  if (mark) { label.appendChild(deltaButton(mark)); row.classList.add('changed'); }
  if (f.control === 'segments') {
    const box = el('div', 'segments');
    f.segments.forEach((g, i) => {
      if (g.kind !== 'text') { box.appendChild(el('span', 'chip', g.text)); return; }
      if (!g.text && (i === 0 || i === f.segments.length - 1)) return;  // an empty first or last part: nothing to edit
      const input = el('input'); input.value = g.text; input.dataset.old = g.text; input.spellcheck = true;
      input.size = Math.max(4, g.text.length + 1); input.setAttribute('aria-label', `${f.label}, part ${i + 1}`);
      const gf = { ...f, field: g.field, rowField: f.field, old: g.text, label: f.label };
      input.addEventListener('keydown', ev => {
        if (ev.key === 'Enter') { ev.preventDefault(); input.send(); }
        if (ev.key === 'Escape') input.value = input.dataset.old;
      });
      input.send = () => submit(sel, gf, input);
      box.appendChild(input);
    });
    row.appendChild(box);
    extras();
    menu.add('Ask Claude to change this text…', () => preparedRequest('interpolated', sel, f.field));
    if (f.hint) row.appendChild(richText(el('div', 'hint'), f.hint));
    row.appendChild(el('div', 'result'));
    return row;
  }
  const input = el('input');
  input.value = f.old; input.dataset.old = f.old; input.spellcheck = f.control === 'text';
  input.setAttribute('aria-label', f.label);
  if (f.readOnly || f.control === 'tokens' || f.control === 'system') input.readOnly = true;
  if (input.readOnly) input.tabIndex = f.readOnly ? 0 : -1;
  input.addEventListener('keydown', ev => {
    if (ev.key === 'Enter' && !input.readOnly) { ev.preventDefault(); input.send(); }
    if (ev.key === 'Escape') input.value = input.dataset.old;
  });
  input.send = () => submit(sel, f, input);
  row.appendChild(input);
  extras();
  if (f.liveKey) scrub(label, input, sel, f);
  const b = branchLine(f); if (b) row.appendChild(b);
  // Options and shortcuts sit under the field as buttons (the pane draws a <datalist> far from the field). A click is a Return.
  if (f.mark) { const m = el('div', 'markline'); m.appendChild(el('span', 'mark', f.mark)); row.appendChild(m); }
  const choices = (f.readOnly ? [] : (f.options || [])).map(o => ({ value: o.value, text: o.label || o.value, o }))
    .concat((f.shortcuts || []).map(o => ({ value: o.value, text: o.label, o, shortcut: true })));
  if (choices.length) {
    const opts = el('div', 'opts');
    if (f.control === 'number') opts.classList.add('inline');
    opts.setAttribute('role', 'group'); opts.setAttribute('aria-label', `${f.label} choices`);
    const markCur = (v = input.dataset.old) => {
      for (const b of opts.querySelectorAll('.opt[data-value]')) {
        const on = b.dataset.value === v; b.classList.toggle('cur', on); b.setAttribute('aria-pressed', on ? 'true' : 'false');
      }
    };
    input.markOption = markCur;
    let group = undefined, first = choices[0] && choices[0].o.group, more = null;
    for (const c of choices) {
      // Colours: the current token's group first; the other groups fold behind one button (72 tokens on a large app).
      if (c.o.group !== undefined && c.o.group !== group) {
        group = c.o.group;
        if (group !== first && !more) {
          const rest = choices.filter(x => x.o.group !== undefined && x.o.group !== first).length;
          const tb = el('button', 'opt more', `More colours (${rest})`); tb.type = 'button'; tb.setAttribute('aria-expanded', 'false');
          more = el('div', 'opts more-colours'); more.hidden = true;
          tb.addEventListener('click', () => {
            more.hidden = !more.hidden; tb.setAttribute('aria-expanded', more.hidden ? 'false' : 'true');
            tb.textContent = more.hidden ? `More colours (${rest})` : 'Fewer colours';
          });
          opts.appendChild(tb); opts.appendChild(more);
        }
        (more || opts).appendChild(el('div', 'group', group || ''));
      }
      const short = c.shortcut ? c.text : (c.text.includes('.') && !c.text.startsWith('.') ? c.text.slice(c.text.lastIndexOf('.') + 1) : c.text);
      const btn = el('button', 'opt' + (c.shortcut ? ' shortcut' : ''));
      if (c.o.dark !== undefined) btn.appendChild(swatch(c.o));
      btn.appendChild(document.createTextNode(short));
      btn.type = 'button'; btn.dataset.value = c.value; btn.title = c.value;
      btn.addEventListener('click', async () => {
        if (busy(input)) return;
        input.value = c.value; await submit(sel, f, input); markCur();
      });
      (more || opts).appendChild(btn);
    }
    markCur();
    row.appendChild(opts);
  }
  if (f.control === 'number') {  // a number sits with its mark and its token shortcuts on one line, as in any inspector
    const line = el('div', 'numline');
    input.replaceWith(line); line.appendChild(input);
    for (const x of [...row.children]) if (x.classList.contains('markline') || x.classList.contains('inline')) line.appendChild(x);
  }
  if (f.hint) row.appendChild(richText(el('div', 'hint'), f.hint));
  if (f.note && !f.readOnly) row.appendChild(richText(el('div', 'hint'), f.note));
  // Step 14: where a followed parameter is set ("Used at …"), and "Try again" when the 15 s ran out (H9).
  if (f.usedAt) row.appendChild(richText(el('div', 'hint usedat'), f.usedAt.text));
  if (f.retry) {
    const b = el('button', null, 'Try again'); b.type = 'button';
    b.addEventListener('click', () => loadFields(sel));
    const w = el('div', 'opts'); w.appendChild(b); row.appendChild(w);
  }
  // Step 17 (spec 6.3): a value on a component used in more than one place can get a parameter of its own; the item
  // shows once the scope line knows the count. A followed value is already this use's own argument.
  // Slice 7 step 10b: an override (`.environment(\.key, v)`) is already this use's own value.
  if (!f.readOnly && !f.at && f.kind !== 'metric' && !f.insert && f.modifier !== 'environment') {  // plan 6 step 8: a `*Metrics` constant isn't a parameter (§6.3)
    menu.add('Only this use…', () => preparedRequest('only-this-use', sel, f.field), 'onlyuse');
  }
  if (f.newColour) menu.add('New colour…', () => preparedRequest('new-colour', sel, f.field));
  // Spec 6.4: a token's own value has no hand field; the row can ask Claude, showing its value and use count.
  if (f.control === 'tokens' && f.kind !== 'metric' && f.kind !== 'helper' && !f.newColour && !f.readOnly && f.class && f.class.kind === 'token') {
    menu.add('Change this token…', async () => {
      const r = await preparedRequest('change-token', sel, f.field);
      if (r && r.info) {
        const i = r.info, line = row.querySelector('.tokeninfo') || row.appendChild(el('div', 'hint tokeninfo'));
        richText(line, `\`${f.old}\` = ${i.value || '?'} · ` + (i.uses == null ? "Can't count uses: the build server isn't working"
          : `used ${i.uses} time${i.uses === 1 ? '' : 's'}`) + ` · ${i.definedIn}:${i.line}`);
      }
    });
  }
  row.appendChild(el('div', 'result'));
  return row;
}
// Slice 7 step 10 (7a): the selection's property set (`/api/props`): every row of its element kind, set or not, each with
// where its value comes from. A row the selection's own line sets is today's row and edits as in 0.7.1; the others are
// read-only here (rule 46), with their origin line and "Ask Claude…" in their ⋯. The words come with the answer (`ui`).
const fmt = (s, vars) => String(s || '').replace(/\{(\w+)\}/g, (m, k) => (vars[k] != null ? vars[k] : m));
// A narrow panel wraps a line at its " · " parts, never leaving the "·" alone at a line's start.
function keepDots(node) {
  for (const n of node.childNodes) if (n.nodeType === 3) n.data = n.data.replace(/ ·/g, '\u00a0·');
  return node;
}
// Past 4 s (a cold helper after a restart) the rows show as in 0.7.1, and draw again when the answer comes, unless a
// field has focus by then.
async function propsFor(sel) {
  const usable = p => (p && p.ok && Array.isArray(p.props) && p.ui ? p : null);
  // Slice 7 step 10b: a late answer is kept and drawn by the redraw itself, which doesn't ask again. Asking again could be
  // late too, and the set never came (step 9's run).
  const c = propsFor.late;
  if (c && c.key === sel.key && Date.now() - c.at < 15000) { propsFor.late = null; propsFor.ui = c.p.ui; return c.p; }
  const ask = api('/api/props', { path: sel.path, line: sel.line, column: sel.column, key: sel.key, name: sel.name }).catch(() => null);
  let late = false;
  const p = await Promise.race([ask, new Promise(res => setTimeout(() => { late = true; res(null); }, 4000))]);
  if (late) ask.then(q => {
    const F = $('fields');
    if (!usable(q) || fieldsFor !== sel.key || F.contains(document.activeElement)) return;
    propsFor.late = { key: sel.key, p: usable(q), at: Date.now() }; loadFields(sel);
  });
  if (usable(p)) propsFor.ui = p.ui;
  return usable(p);
}
// The origin's layer: the runtime's tag when it named one, else a layer on that file:line (keys are `Module/File.swift:L:C`).
// A view used in several places has a layer per copy: the copy inside the selection first, then one around it.
function originLayer(o) {
  const rows = [...$('layers').children];
  const tail = o.path && o.line ? `${o.path.split('/').pop()}:${o.line}:` : null;
  const onLine = d => {
    const k = d.dataset.key || '', i = tail ? k.lastIndexOf(tail) : -1;
    return i >= 0 && (i === 0 || k[i - 1] === '/') && /^\d+$/.test(k.slice(i + tail.length));
  };
  let found = o.tag ? rows.filter(d => d.dataset.key === o.tag) : [];
  if (!found.length && tail) found = rows.filter(onLine);
  const me = state && state.selected && state.selected.id ? String(state.selected.id) : null;
  return (me && (found.find(d => d.dataset.id.startsWith(me + '/')) || found.find(d => me.startsWith(d.dataset.id + '/'))))
    || found[0] || null;
}
// The origin line under a row (#8 §2). Its place (file:line), or its first name when no place is written, selects the
// origin's layer when it has one; otherwise the place stays text (#8 §7).
function originLine(o, ui) {
  const box = keepDots(richText(el('div', 'origin'), o.text));
  const layer = originLayer(o);
  if (!layer) return box;
  const where = o.path && o.line ? `${o.path.split('/').pop()}:${o.line}` : null;
  let link = null;
  for (const n of [...box.childNodes]) {
    const at = where && n.nodeType === 3 ? n.data.indexOf(where) : -1;
    if (at < 0) continue;
    const hit = n.splitText(at); hit.splitText(where.length);
    link = el('button', 'lnk', where); hit.replaceWith(link);
    break;
  }
  if (!link) {
    const code = box.querySelector('code');
    if (!code) return box;
    link = el('button', 'lnk'); code.replaceWith(link); link.appendChild(code);
  }
  link.type = 'button'; link.title = layer.dataset.key;
  link.setAttribute('aria-label', `${link.textContent}, ${ui.go}`);
  link.addEventListener('click', () => insp('row', { id: layer.dataset.id }));
  return box;
}
function branchOf(b, ui) {
  const w = el('div', 'sub');
  const when = b.condition != null
    ? fmt(ui.when, { condition: '`' + (b.branch === 'else' ? `!(${b.condition})` : b.condition) + '`' })
    : fmt(ui.forCases, { cases: '`' + b.branch + '`' });
  keepDots(richText(w, `${when} · \`${b.text}\``));
  if (b.showing) w.appendChild(el('span', 'pill on inline', 'on screen'));
  if (b.origin && b.origin.text) w.appendChild(originLine(b.origin, ui));
  return w;
}
function propRow(sel, p, ui) {
  const o = p.origin || {};
  const unset = p.set === 'unset' && o.kind !== 'above';
  const row = el('div', 'field prop ro' + (unset ? ' unset' : ''));
  row.dataset.label = p.label; row.dataset.prop = p.prop;
  const label = humps(el('label', 'flabel'), p.label); label.htmlFor = 'prop-' + p.prop;
  row.appendChild(label);
  const menu = rowMenu(row);
  const input = el('input'); input.id = 'prop-' + p.prop; input.value = p.value || ''; input.readOnly = true; input.tabIndex = 0;
  input.spellcheck = false;
  row.appendChild(input);
  menu.add(ui.ask, () => preparedRequest('row', sel, null, { prop: p.prop }));  // ⋯ right after the field, for Tab (step 10b)
  for (const b of p.branches || []) row.appendChild(branchOf(b, ui));
  // Padding per side: a line each; each names its own origin only when the sides' origins differ (#11).
  const sides = p.sides || [], own = new Set(sides.map(s => (s.origin || {}).text)).size > 1;
  for (const s of sides) {
    if (s.edit) { row.appendChild(editRow(sel, Object.assign({}, s, { prop: p.prop, label: s.edit.label }), ui, true)); continue; }
    const w = keepDots(richText(el('div', 'sub'), `${s.edges} · \`${s.value}\``));
    for (const b of s.branches || []) w.appendChild(branchOf(b, ui));
    if (own && s.origin && s.origin.text) w.appendChild(originLine(s.origin, ui));
    row.appendChild(w);
  }
  if (o.text && !own && !sides.some(s => s.edit)) row.appendChild(originLine(o, ui));
  if (p.note) row.appendChild(richText(el('div', 'hint'), p.note));
  // 7a's reason on every row that isn't the selection's line stays on the field (its title); a real reason shows.
  if (p.hint && p.hint !== ui.readSide) row.appendChild(richText(el('div', 'hint reason'), p.hint));
  else if (p.hint) input.title = p.hint;
  row.appendChild(el('div', 'result'));
  return row;
}
// Slice 7 step 7 (7b): a row nothing sets that the panel can write. It's today's row (typing, options, token hints), its
// field `+<prop>`: Return inserts on the selection, starting from the effective value; it keeps its origin line and the
// unset look until the rows draw again with the new line.
// Slice 7 step 8: the same row for a value written somewhere else (`edit.at`: its style's body, a `*Metrics`
// declaration, the use of the view that reads a key), named by its origin line before you type (rule 42). Its ⋯ holds
// "Ask Claude…", Reset where the write is the selection's own (an override), and the other places (`alts`).
function editRow(sel, p, ui, side) {
  const f = Object.assign({}, p.edit, { label: p.edit.label || p.label, menuExtra: [] });
  if (!side) f.menuExtra.push([ui.ask, () => preparedRequest('row', sel, null, { prop: p.prop })]);
  if (f.reset) f.menuExtra.push([ui.reset, on => resetRow(sel, { label: f.label, reset: f.reset }, on)]);
  let row = null;
  for (const a of p.alts || []) f.menuExtra.push([a.label, a.ask
    ? () => preparedRequest('row', sel, null, { prop: p.prop, only: a.ask === 'only' })
    : () => altRow(sel, row, a, ui)]);
  row = fieldRow(sel, f);
  row.classList.add('prop'); if (p.set === 'unset') row.classList.add('unset');
  row.dataset.prop = p.prop;
  const o = p.origin || {};
  // A metric's own note already says where the edit lands and how often it's used: no second line for the same thing.
  if (o.text && !(o.kind === 'metric' && f.note)) row.insertBefore(originLine(o, ui), row.querySelector(':scope > .result'));
  if (p.hint && !p.readOnly && p.hint !== ui.readSide) row.insertBefore(richText(el('div', 'hint reason'), p.hint), row.querySelector(':scope > .result'));
  return row;
}
const insertRow = editRow;
// ⋯'s other place: its own field under the row, with the line saying where it writes; Close leaves it.
function altRow(sel, row, a, ui) {
  const open = row.querySelector(':scope > .alt');
  if (open) open.remove();
  const box = el('div', 'alt');
  const f = Object.assign({}, a.edit, { menuExtra: [] });
  const r = fieldRow(sel, f);
  r.insertBefore(keepDots(richText(el('div', 'origin'), a.line)), r.querySelector(':scope > .result'));
  const close = el('button', 'lnk', ui.close); close.type = 'button';
  close.addEventListener('click', () => { box.remove(); row.querySelector('input') && row.querySelector('input').focus(); });
  box.append(r, close);
  row.insertBefore(box, row.querySelector(':scope > .result'));
  const input = r.querySelector('input'); if (input) input.focus();
}
// "Reset to default" on a row the selection's line sets: the helper removes its modifier or argument (`-<prop>`), then the
// rows draw again.
function resetRow(sel, p, row) {
  for (const i of row.querySelectorAll('input')) if (typedIn(i)) i.value = i.dataset.old;  // Reset takes the place of what was typed
  return track(moveRows(reset(sel, p)));
}
async function reset(sel, p) {
  let r;
  try {
    r = await api('/api/edit', { path: sel.path, line: sel.line, column: sel.column, key: sel.key, name: sel.name || null,
      field: p.reset.field, expect: p.reset.expect, value: '', label: p.label, returnAt: performance.timeOrigin + performance.now(),
      selection: { path: sel.path, line: sel.line, column: sel.column, key: sel.key, name: sel.name || null } });
  } catch (e) { r = { ok: false, line: "Didn't write: the helper didn't answer" }; }
  const text = r.line || (r.ok ? '' : (r.error || "Didn't write"));
  if (text) addLine(text, r.ok ? 'ok' : 'bad');
  if (!r.ok || fieldsFor !== sel.key) return;
  reviewAt = 0;
  await readAgain(sel);  // the row is unset now; drawn again, its result line put back as an insert's is
  const again = [...$('fields').querySelectorAll('.field')].find(n => n.dataset.label === p.label);
  const res = again && again.querySelector(':scope > .result');
  if (res && text) { res.replaceChildren(icon('check')); res.appendChild(richText(el('span'), text)); res.className = 'result ok'; }
}
// Where a property row goes: its group, or behind "More" when it's a More row nothing sets (#7 §4).
function propHidden(p) { return p.more && p.set === 'unset' && (p.origin || {}).kind !== 'above'; }
// Step 11 (seen at the gate): a row's name such as "InboxEntrance" may break where a word starts inside it, never mid-word.
function humps(node, text) {
  const parts = String(text || '').split(/(?<=[a-z])(?=[A-Z])/);
  parts.forEach((t, i) => { if (i) node.appendChild(document.createElement('wbr')); node.appendChild(document.createTextNode(t)); });
  return node;
}
let countingFor = null, fieldsRun = 0;
// The same view, read again: its rows stay until the new ones are in hand, and a field being typed in keeps its text and its
// focus. Until then no value is sent from the old rows (`rowsReading`).
function readAgain(sel) {
  const p = rowsReading = loadFields(sel, true), done = () => { if (rowsReading === p) rowsReading = null; };
  p.then(done, () => { done(); if (fieldsFor === sel.key) fieldsFor = undefined; });  // the next look reads them again
  return p;
}
async function loadFields(sel, again) {  // a newer read takes over from one still waiting
  const at = written, F = $('fields'), run = ++fieldsRun, over = () => fieldsFor !== sel.key || run !== fieldsRun;
  const clear = () => { withoutLeaving(() => F.replaceChildren()); F.className = 'fields'; };
  if (!again) clear();
  if (!sel || !sel.path) { F.className = 'fields muted small'; F.textContent = sel ? 'This view has no source line I can edit.' : 'Nothing selected.'; return; }
  // Plan 5 step 14: the ancestors' keys, nearest first, let the helper follow a parameter up to its caller's argument.
  // Plan 6 step 7: `defer` brings the rows at once, a parameter row as "Still following…" until its follow comes back.
  const keys = ancestorKeys(sel).keys;
  const propsP = propsFor(sel);  // asked alongside, so the rows draw once, in their places
  const r = await api('/api/fields', { path: sel.path, line: sel.line, column: sel.column, key: sel.key, keys, defer: true });
  if (again) await propsP;
  if (over()) return;
  if (again && at !== written) return readAgain(sel);  // a write landed meanwhile: this answer is from before it
  let keep = null;
  if (again) { keep = focusOf(F); if (keep) keep.at = placeOf(keep.input); clear(); }
  if (!r.ok) {
    F.className = 'fields muted small'; F.textContent = r.error || 'No values to edit here.';
    if (keep) restoreFocus(F, keep);  // no row to give the text back to: said
    return;
  }
  // Slice 8 step 4 (#21 §5, §6): what this view is part of is the Component tile, folded by default. Its folding line
  // ("{name} component · N places in code · M on screen") pins under the tab bar while the rows scroll, open or closed (H6);
  // opened, it lists the places (file:line), then the component rule and where it is defined.
  const comp = r.component && r.definition && (r.definition.text.match(/`([^`]+)`/) || [])[1];
  const tile = el('section', 'tile fold comptile'); tile.id = 'compTile'; if (comp) tile.dataset.named = '1';
  const head = el('button', 'fold-head'); head.type = 'button'; head.id = 'compHead';
  head.setAttribute('aria-expanded', 'false'); head.setAttribute('aria-controls', 'compBody');
  // Slice 8 step 11 (frame 11): the component glyph in a box, the name over the summary, the chevron at the right.
  const cbox = el('span', 'cbox'); cbox.appendChild(icon('k-component'));
  const ctext = el('span', 'ctext');
  ctext.append(el('span', 'fold-title', comp ? `${comp} component` : 'Component'),  // final (round 7)
    el('span', 'fold-sum', 'Counting places in code…'));
  head.append(cbox, ctext, icon('chev', 'disc'));
  const scope = el('div', 'fold-body scopebox'); scope.id = 'compBody'; scope.hidden = true;
  const about = el('div', 'scopeabout');
  if (r.component) about.appendChild(el('div', 'component', r.component));  // spec 9.10: the rule that made it one
  // Plan 6 step 7 (H5): a component as used here shows the call's own fields, and where the component is defined.
  if (r.definition) {
    const d = richText(el('div', 'definition'), r.definition.text);
    d.appendChild(document.createTextNode('  ·  ⌥↓ goes inside'));  // final (round 3)
    about.appendChild(d);
  }
  scope.appendChild(about);
  tile.append(head, scope); F.appendChild(tile);
  bindFold(tile, 'component', false);
  loadPlaces(sel, scope, head.querySelector('.fold-sum'));
  // Slice 8 step 5 (#18): the slow first answer. The rows the line sets show at once; the rest keep their place as quiet bars
  // (no words, never animated, aria-hidden) in tiles marked aria-busy, until the answer or the 4 s fallback to 0.7.1's rows.
  // A field that has focus by then keeps it, and what was typed in it.
  let P = await Promise.race([propsP, new Promise(res => setTimeout(() => res(WAITING), 0))]);
  if (over()) return;
  if (P === WAITING) {
    drawWaiting(sel, F, r);
    P = await propsP;
    if (over()) return;
    keep = focusOf(F);
    withoutLeaving(() => { for (const n of [...F.children]) if (n !== tile) n.remove(); });
  }
  if (P && P.kind) setHeroKind(sel, P.kind);  // slice 8 step 4: the hero's glyph by the selection's own kind
  const editable = r.fields.filter(f => !f.readOnly || f.pending);
  fieldRow.lastHeader = null; scrub.hinted = false;
  const pendingRows = new Map();
  // Rows in groups, as in any inspector: Text, Layout, Appearance, then the rest; the order within a group is the code's.
  const groupBox = name => {
    let g = F.querySelector(`.fgroup[data-group="${name}"]`);
    if (!g) { g = el('section', 'fgroup'); g.dataset.group = name; g.appendChild(el('h3', 'glabel', name)); F.appendChild(g); }
    return g;
  };
  const ordered = GROUPS.map(g => g.name).concat(['Other']);
  const used = new Set();  // today's rows already shown
  const when = (P && P.ui && P.ui.when) || (propsFor.ui && propsFor.ui.when);
  const placed = new Map();  // field → its group, so a ternary's read-only branch joins its twin's card
  const put = (name, f) => {
    used.add(f); placed.set(f, name);
    const node = fieldRow(sel, f);
    if (f.pending) pendingRows.set(f.field, node);
    const g = groupBox(name);
    if (when && f.branch && /^(then|else)$/.test(f.branch.branch)) branchCard(g, f).appendChild(toBranchLine(node, f, when));
    else g.appendChild(node);
  };
  const hidden = [];
  if (P) {
    // The view's own text leads the Text group; then the kind's rows in order: today's row where the line sets it, else
    // the property row; then today's rows no property claims, in their groups as before.
    const byField = new Map(r.fields.map(f => [f.leaf || f.field, f]));  // a `*Metrics` row keeps its leaf apart
    for (const f of editable) if (f.control === 'segments' || f.family === 'text') put('Text', f);
    for (const p of P.props) {
      // Slice 7 step 8: a side written on the line whose value is read from somewhere else (`gutter`, a key's value) is
      // edited there (the override, the declaration); its row takes the place of today's row for that side's leaf.
      const away = p.set === 'line' ? (p.sides || []).filter(s => s.edit && (s.edit.at || /^[+=~-]/.test(s.edit.field))) : [];
      for (const s of away) for (const id of s.fields || []) { const t = byField.get(id); if (t) used.add(t); }
      const mine = p.set === 'line' ? (p.fields || []).map(id => byField.get(id)).filter(f => f && !used.has(f)) : [];
      if (mine.length || away.length) {
        // Today's row under the property's name when it is the property's one value ("Size", not "TypeStyle").
        const one = new Set(mine.map(f => f.label)).size === 1;
        if (p.reset && mine.length) mine[0].menuExtra = [[P.ui.reset, row => resetRow(sel, p, row)]];  // slice 7 step 7 (7b)
        for (const f of mine) put(p.group, one && !away.length ? Object.assign(f, { label: p.label }) : f);
        for (const s of away) groupBox(p.group).appendChild(editRow(sel, Object.assign({}, s, { prop: p.prop, label: s.edit.label }), P.ui, true));
        continue;
      }
      if (p.set === 'line' && (p.fields || []).some(id => byField.has(id))) continue;
      if (p.edit) { const t = byField.get(p.edit.leaf || p.edit.field); if (t) used.add(t); }  // drawn once, as the property's
      for (const s of p.sides || []) if (s.edit) { const t = byField.get(s.edit.leaf || s.edit.field); if (t) used.add(t); }
      if (propHidden(p)) { hidden.push(p); continue; }
      groupBox(p.group).appendChild(p.edit ? insertRow(sel, p, P.ui) : propRow(sel, p, P.ui));
    }
  }
  for (const name of ordered) for (const f of editable.filter(x => !used.has(x) && groupOf(x) === name)) put(name, f);
  for (const f of r.fields) {
    if (!f.branch || !f.readOnly || f.pending || used.has(f)) continue;
    const twin = [...placed.keys()].find(x => x.branch && branchKey(x) === branchKey(f));
    if (twin) put(placed.get(twin), f);
  }
  for (const name of ordered) { const g = F.querySelector(`.fgroup[data-group="${name}"]`); if (g) F.appendChild(g); }
  const folded = r.fields.filter(f => f.readOnly && !f.pending && !used.has(f));
  // A lone "Other" group needs no heading.
  const groups = F.querySelectorAll('.fgroup');
  if (groups.length === 1) groups[0].classList.add('solo');
  // Slice 7 step 8: a component's rows can be written in its body or on its use while the line itself has nothing.
  const propWrites = P && P.props.some(p => p.edit || (p.sides || []).some(s => s.edit));
  if (!editable.length && !propWrites) {
    F.appendChild(el('div', 'muted', 'No values I can edit on this view.'));
    nearestEditable(sel, F);
  }
  // Spec 6.2 "Width and height" / 13.2 row 8: with no `frame`, the measured size is information only.
  if (!P && !r.fields.some(f => f.modifier === 'frame') && sel.rect && sel.rect.length === 4) {  // the property rows measure it
    const info = el('div', 'field info');
    info.appendChild(el('label', 'flabel', 'Size'));
    info.appendChild(el('div', 'measured', `${Math.round(sel.rect[2])} × ${Math.round(sel.rect[3])} pt, measured (no frame in code)`));
    const layout = F.querySelector('.fgroup[data-group="Layout"]');
    if (layout) layout.appendChild(info); else F.appendChild(info);
  }
  // Slice 8 step 5: More (n) is a folding tile; open, it grows downward with the rows inside.
  if (hidden.length) {
    const t = foldTile('propsmore', 'moreBody', fmt(P.ui.more, { n: hidden.length }));
    for (const p of hidden) t.body.appendChild(p.edit ? insertRow(sel, p, P.ui) : propRow(sel, p, P.ui));
    F.appendChild(t.tile); bindFold(t.tile, 'more', false);
  }
  // Slice 7 step 9 (7b): "+ Add" goes once the rows come from `props`: the kind's own rows (and "More") are written in
  // place, and one "Ask Claude…" is left for anything outside the set (#9 §7).
  // While `props` is late, the words of an earlier answer give the same button. Slice 8 step 5: the Add grid is gone; before
  // any answer the quiet bars stood in for it, and the 0.7.1 rows after 4 s have no button until the answer redraws them.
  const ui = P ? P.ui : propsFor.ui;
  if (ui) F.appendChild(askButton(sel, ui));
  if (folded.length) {
    const t = noEditTile(F);
    fieldRow.lastHeader = null;
    for (const f of folded) t.put(f, fieldRow(sel, f));
    t.count();
  }
  if (P) rowShapes[sel.name] = Object.fromEntries([...F.querySelectorAll(':scope > .fgroup')].map(g =>
    [g.dataset.group, [...g.querySelectorAll(':scope > .field, :scope > .exprcard > .field')].map(n => (n.classList.contains('prop') ? 'b' : 'l'))]));
  if (keep) restoreFocus(F, keep);
  if (r.following) followPending(sel, keys, F, pendingRows);
  // Uses still being counted (the index is being built): asked again once, unless a field has focus by then (rule 41).
  if (P && P.counting && countingFor !== sel.key) {
    countingFor = sel.key;
    setTimeout(() => { if (fieldsFor === sel.key && !F.contains(document.activeElement)) loadFields(sel); }, 2500);
  }
}
// Each "Still following…" row replaced by its value, or by its reason (moved under "Not editable here"); H9's 15 s stand.
async function followPending(sel, keys, F, pendingRows) {
  let r;
  try { r = await api('/api/fields/follow', { path: sel.path, line: sel.line, column: sel.column, key: sel.key, keys }); }
  catch (e) { r = { ok: false }; }
  if (fieldsFor !== sel.key) return;
  for (const [field, node] of pendingRows) {
    const f = r.ok ? (r.fields || []).find(x => (x.selectedField || x.field) === field) : null;
    if (!f) { const h = node.querySelector('.hint'); if (h) h.textContent = "Couldn't follow this"; continue; }  // final (round 3)
    fieldRow.lastHeader = null;
    const fresh = fieldRow(sel, f);
    if (!f.readOnly) { node.replaceWith(fresh); continue; }
    const g = node.closest('.fgroup');
    node.remove();
    // Step 11 (seen at the gate): a group whose only row turned out read-only keeps no empty heading.
    if (g && !g.querySelector('.field, .exprcard')) g.remove();
    const t = noEditTile(F); t.put(f, fresh); t.count();
  }
}
// Plan 5 step 7: prepared requests. The helper writes the draft; the box shows it; nothing leaves before Send (rule 29).
async function preparedRequest(kind, sel, field, extra) {
  const r = await api('/api/prepare', { kind, field: field || null, selection: lastSel || sel,
    keys: kind === 'only-this-use' ? ancestorKeys(sel).keys : undefined, ...(extra || {}) });
  if (r && r.ok) prepare(kind.split(':')[0], r.text, r.rebuild);
  else addLine(`Couldn't prepare the request: ${(r && r.error) || 'no answer'}`, 'bad');
  return r;
}
// Slice 8 step 5 (#18): one quiet "Ask Claude…" text button under the tiles, for anything outside the set.
function askButton(sel, ui) {
  const w = el('div', 'askbox');
  const b = el('button', 'quiet', ui.ask); b.type = 'button'; b.prepend(icon('plus'));  // step 11: frame 11's "+ Add" row
  b.addEventListener('click', () => preparedRequest('add:other', sel));
  w.appendChild(b);
  return w;
}
// Slice 8 step 5: More (n) and "Not editable here (n)" are folding tiles (step 3's), each remembered for the session.
function foldTile(cls, id, title) {
  const tile = el('section', 'tile fold ' + cls);
  const head = el('button', 'fold-head'); head.type = 'button';
  head.setAttribute('aria-expanded', 'false'); head.setAttribute('aria-controls', id);
  head.append(icon('chev', 'disc'), el('span', 'fold-title', title));
  const body = el('div', 'fold-body'); body.id = id; body.hidden = true;
  tile.append(head, body);
  return { tile, head, body };
}
function noEditTile(F) {
  let tile = F.querySelector(':scope > .noedit');
  if (!tile) { tile = foldTile('noedit', 'noEditBody', '').tile; F.appendChild(tile); bindFold(tile, 'noedit', false); }
  const body = tile.querySelector(':scope > .fold-body');
  // Step 11 (seen at the gate): a ternary here is the same one card as in the groups, a line per branch; each branch counts.
  const put = (f, node) => {
    const when = propsFor.ui && propsFor.ui.when;
    if (f.branch && (f.branch.branch === 'then' || f.branch.branch === 'else') && when) branchCard(body, f).appendChild(toBranchLine(node, f, when));
    else body.appendChild(node);
  };
  return { tile, body, put, count: () => { tile.querySelector('.fold-title').textContent = `Not editable here (${body.querySelectorAll(':scope > .field, :scope > .exprcard > .field').length})`; } };
}
// Slice 8 step 5: while the first props answer is out, the line's own rows and a quiet bar for each row still to come, in the
// order the last view of that name drew them (two bars a tile when there's none yet).
const WAITING = Symbol('waiting');
const rowShapes = {};
function drawWaiting(sel, F, r) {
  const lines = {};
  for (const f of r.fields.filter(x => !x.readOnly || x.pending)) {
    const g = f.control === 'segments' || f.family === 'text' ? 'Text' : groupOf(f);
    (lines[g] = lines[g] || []).push(f);
  }
  const shape = rowShapes[sel.name];
  const names = GROUPS.map(g => g.name).concat(['Other'])
    .filter(n => lines[n] || (shape ? shape[n] : n === 'Layout' || n === 'Appearance'));
  fieldRow.lastHeader = null; scrub.hinted = false;
  for (const name of names) {
    const g = el('section', 'fgroup'); g.dataset.group = name; g.setAttribute('aria-busy', 'true');
    g.appendChild(el('h3', 'glabel', name));
    const rows = [...(lines[name] || [])];
    for (const m of (shape && shape[name]) || rows.map(() => 'l').concat(['b', 'b'])) {
      if (m === 'b') g.appendChild(barRow());
      else if (rows.length) g.appendChild(fieldRow(sel, rows.shift()));
    }
    for (const f of rows) g.appendChild(fieldRow(sel, f));
    F.appendChild(g);
  }
}
function barRow() {
  const b = el('div', 'field bar'); b.setAttribute('aria-hidden', 'true');
  b.append(el('span', 'lbar'), el('span', 'vbar'));
  return b;
}
function focusOf(F) {
  let a = document.activeElement;
  if (!a || a.tagName !== 'INPUT' || !F.contains(a)) a = typed()[0];  // focus on its row's own ⋯ or choices
  if (!a) return null;
  const row = a.closest('.field');
  return { input: a, field: row && row.dataset.field, label: a.getAttribute('aria-label'), value: a.value,
    typed: typedIn(a),  // read-only: its value is on its way to the file already
    start: a.selectionStart, end: a.selectionEnd };
}
function restoreFocus(F, k) {
  // The row can come back under the property's name ("Size" for its typeStyle value): the same field, its label if it kept it.
  const same = [...F.querySelectorAll('.field input')].filter(i => i.closest('.field').dataset.field === k.field);
  const input = k.at ? atPlace(k.at) : same.find(i => i.getAttribute('aria-label') === k.label) || same[0];
  if (!input) { if (k.typed) addLine(rowsChanged(k.value), 'bad'); return; }
  if (k.typed && !input.readOnly) input.value = k.value;
  input.focus();
  try { input.setSelectionRange(k.start, k.end); } catch (e) { /* not a text field */ }
}
function ancestorKeys(sel, max = 40) {
  // The selection's ancestors in the layers list, nearest first.
  const rows = [...$('layers').children];
  // By the row's id, not its key: a component used several times on one screen has one key per copy (step 12 finding).
  let i = sel.id != null ? rows.findIndex(d => d.dataset.id === String(sel.id)) : -1;
  if (i < 0) i = rows.findIndex(d => d.dataset.key === sel.key);
  const keys = [], ids = [];
  if (i < 0) return { keys, ids };
  let indent = parseFloat(rows[i].style.paddingLeft);
  for (let j = i - 1; j >= 0 && keys.length < max; j--) {
    const p = parseFloat(rows[j].style.paddingLeft);
    if (p < indent) { keys.push(rows[j].dataset.key); ids.push(rows[j].dataset.id); indent = p; }
  }
  return { keys, ids };
}
// Slice 8 step 4 (#21 §5): the Component tile's folding line, "N places in code · M on screen", from the places answer's
// numbers; while counting, or when N can't be had, the helper's own line.
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
function placesLine(r) {
  if (r.state !== 'ready' || r.n == null) return r.line || '';
  const sc = r.screen || {}, parts = [`${plural(r.n, 'place')} in code${r.previews ? ` (+ ${plural(r.previews, 'preview')})` : ''}`];  // final (round 7)
  if (sc.m != null) parts.push(`${sc.m} on screen`);
  if (sc.k != null) parts.push(`${sc.k} behind other views`);
  return parts.join(' · ');
}
async function loadPlaces(sel, scope, sum, tries = 0) {
  const r = await api('/api/places', { key: sel.key });
  const tile = scope.closest('.comptile');
  if (fieldsFor !== sel.key || !scope.isConnected) return;
  if (!r.ok) { if (!scope.querySelector('.scopeabout').children.length) tile.remove(); else sum.textContent = ''; return; }
  sum.textContent = placesLine(r);
  const ttl = tile.querySelector(':scope > .fold-head .fold-title');  // the type counted names the tile when the rows didn't
  if (r.type && ttl && !tile.dataset.named) ttl.textContent = `${r.type} component`;
  if (r.state === 'warming' && tries < 10) { setTimeout(() => loadPlaces(sel, scope, sum, tries + 1), 3000); return; }
  // Step 16: one place in code drawn several times; the request (step 17) is the way to separate one copy.
  const head = tile.querySelector(':scope > .fold-head');
  if (r.single && !head.querySelector('.single')) (head.querySelector('.ctext') || head).appendChild(el('span', 'single', r.single));  // on the folding line, so it shows folded
  if ((r.n || 0) > 1 || r.single) for (const w of document.querySelectorAll('#fields .onlyuse')) w.hidden = false;  // step 17
  const list = [...(r.places || []), ...(r.previewPlaces || []).map(p => ({ ...p, preview: true }))];
  if (!list.length && !scope.querySelector('.scopeabout').children.length) {
    // Nothing under the line to open: it stays a line.
    tile.classList.add('closed'); setFold(tile, false); head.removeAttribute('aria-expanded'); head.removeAttribute('aria-controls');
    return;
  }
  for (const p of list) scope.insertBefore(el('div', 'muted place', `${p.path}:${p.line}${p.preview ? ' (preview)' : ''}  ${p.text}`), scope.querySelector('.scopeabout'));
}
async function nearestEditable(sel, F) {
  const { keys: all, ids: allIds } = ancestorKeys(sel);
  const keys = all.slice(0, 12), ids = allIds.slice(0, 12);
  if (!keys.length) return;
  const r = await api('/api/nearest-editable', { keys });
  if (fieldsFor !== sel.key || !r.ok || r.index == null) return;
  const b = el('button', 'primary', `Select the nearest editable view: ${r.name}`); b.type = 'button';
  b.addEventListener('click', () => insp('row', { id: ids[r.index] }));
  const w = el('div', 'walk'); w.appendChild(b); F.insertBefore(w, F.children[1] || null);
}

// Leaving a field applies what was typed in it, as Return does (spec §6). Focus also moves without the field being left: to
// the row's own choices or ⋯ (each writes its own value, or none), to another window (the text stays, unwritten), and when
// the rows are drawn again.
const typedIn = i => !!i && !!i.send && !i.readOnly && i.value !== i.dataset.old && !(dragging && dragging.input === i);
const typed = () => [...$('fields').querySelectorAll('input')].filter(typedIn);  // one at most: leaving a row sends its own
function applyTyped(input) {
  if (!typedIn(input)) return false;
  // "Writing…" makes the row taller, and the click that left the field is still on its way down the page: the line waits
  // until that click, or a double one, has landed where it was aimed. The field dims at once.
  const row = input.closest('.field');
  row.classList.add('just-left'); setTimeout(() => row.classList.remove('just-left'), 500);
  input.send();
  return true;
}
let drawingRows = false;
function withoutLeaving(change) { drawingRows = true; try { change(); } finally { drawingRows = false; } }
$('fields').addEventListener('focusout', ev => {
  const from = ev.target, to = ev.relatedTarget, row = from.closest('.field');
  if (drawingRows || !row || document.activeElement === from) return;  // still the active element: the window lost focus
  if (to && (to.closest('.opts') || to.closest('.rowmenu')) && to.closest('.field') === row) return;
  const left = from.tagName === 'INPUT' ? [from] : [...row.querySelectorAll('input')].filter(i => i !== to && i.closest('.field') === row);
  left.forEach(applyTyped);
});

// A write that adds or takes away a modifier renumbers the view's other fields (`@2.padding.1` becomes `@3.padding.1`, and
// the old id can name another value). So while one is on its way (`rowsMoving`), or the rows are being read again
// (`rowsReading`), any other value waits, and goes to its own row among the new ones. That row is found by what it is, its id
// without the number, its name and its value, and by its order among the rows that are the same in all three.
let rowsMoving = null, rowsReading = null;
const onItsWay = new Set();  // every write not answered and drawn yet
function track(p) { onItsWay.add(p); const done = () => onItsWay.delete(p); p.then(done, done); return p; }
async function allWritten() { while (onItsWay.size) await Promise.allSettled([...onItsWay]); }
function moveRows(p) { rowsMoving = p; const done = () => { if (rowsMoving === p) rowsMoving = null; }; p.then(done, done); return p; }
function sameRows(what) { return [...$('fields').querySelectorAll('input')].filter(i => i.closest('.field') && whatIs(i) === what); }
function whatIs(i) {
  return JSON.stringify([(i.closest('.field').dataset.field || '').replace(/@\d+/g, '@'), i.getAttribute('aria-label'), i.dataset.old]);
}
function placeOf(input) { const what = whatIs(input), all = sameRows(what); return { what, n: all.indexOf(input), of: all.length }; }
function atPlace(at) {
  const all = sameRows(at.what);
  return at.n >= 0 && all.length === at.of ? all[at.n] : null;  // one more or one fewer: no telling which is which
}
const rowsChanged = value => `Didn't write: this view's rows changed before \`${value}\` was sent. Type it again.`;
async function sendOnceRead(sel, input, value) {
  const at = placeOf(input), row = input.closest('.field'), was = input.readOnly;
  input.readOnly = true; row.classList.add('writing');
  let read = true;  // the rows were read again, so their ids are today's
  while (rowsMoving || rowsReading) read = (await Promise.allSettled([rowsMoving || rowsReading]))[0].status === 'fulfilled';
  input.readOnly = was; row.classList.remove('writing'); input.value = input.dataset.old;
  const now = read && fieldsFor === sel.key ? atPlace(at) : null;
  if (!now || !now.send || now.closest('.field').classList.contains('writing')) { addLine(rowsChanged(value), 'bad'); return; }
  now.value = value;
  await now.send();
}

function submit(sel, f, input) { return track(send(sel, f, input)); }
async function send(sel, f, input) {
  const stamp = performance.timeOrigin + performance.now();  // Return, or leaving, for the clock (plan step 13)
  const value = input.value;
  if (value === input.dataset.old) { addLine(`Didn't write: ${f.label} is already ${value}`, 'bad'); return; }
  if (f.control === 'number' && isNaN(Number(value)) && !(f.shortcuts || []).some(s => s.value === value)
      && !(f.familyTokens || []).includes(value)) {  // as the helper's check (fields.allowed)
    addLine(`Didn't write: \`${value}\` isn't a number`, 'bad'); input.value = input.dataset.old; return;
  }
  if (!input.isConnected) { addLine(rowsChanged(value), 'bad'); return; }  // a drag that outlived its row: the id may be another's now
  if (rowsMoving || rowsReading) return sendOnceRead(sel, input, value);
  const p = write(sel, f, input, value, stamp);
  return f.insert || f.origin ? moveRows(p) : p;
}
let written = 0;
async function write(sel, f, input, value, stamp) {
  // While one edit is written (about 2 s), the field takes no other: it says so, and it always unlocks again, even when the
  // call fails (a field that stayed locked ignored every later click and drag, step 15).
  const row = input.closest('.field');
  input.readOnly = true; row.classList.add('writing');
  let r;
  try {
    // A followed parameter (step 14) is written at the call site it was followed to, not on the selected view.
    const at = f.at || { path: sel.path, line: sel.line, column: sel.column, field: f.field };
    r = await api('/api/edit', { path: at.path, line: at.line, column: at.column, key: f.at ? null : sel.key,
      field: f.at ? at.field : f.field, expect: f.old, value, returnAt: stamp, liveKey: f.liveKey || null,
      // Slice 6 step 2: the review's edit line names the field as shown, and a followed one the parameter it went through.
      label: f.label || null, through: f.at && !f.origin ? ((f.trail && f.trail[0] && f.trail[0].name) || f.label || null) : null,
      chain: f.chain || null, name: sel.name || null,  // slice 7 step 7: an insert's stale check, the view's kind
      // Slice 7 step 8: the rows are worked out at the selection; an origin write names what it covers (rule 42).
      selection: { path: sel.path, line: sel.line, column: sel.column, key: sel.key, name: sel.name || null },
      originName: f.origin ? (f.originName || null) : null });
  } catch (e) {
    r = { ok: false, line: "Didn't write: the helper didn't answer" };
    addLine(r.line, 'bad');
  } finally {
    input.readOnly = !!f.readOnly || f.control === 'tokens' || f.control === 'system'; row.classList.remove('writing');
  }
  // The field shows what the file holds now, so a value the helper wrote another way isn't taken for typed text later.
  if (r.ok) { input.dataset.old = r.new; f.old = r.new; written++; }
  input.value = input.dataset.old;
  if (input.markOption) input.markOption();
  // The write's own line under its row (the helper's line when it sent one), and a Δ with the step it became.
  const res = row.querySelector(':scope > .result');
  const text = r.line || (r.ok ? '' : (r.error || "Didn't write"));
  if (res && text) {
    res.replaceChildren(icon(r.ok ? 'check' : 'x')); res.appendChild(richText(el('span'), text));
    res.className = 'result ' + (r.ok ? 'ok' : 'bad'); say(text);
    // The row was drawn again, or another view was picked: its line went with it.
    if (!row.isConnected) toast(text, r.ok ? 'ok' : 'bad');
  }
  if (r.ok) {
    const lab = row.querySelector(':scope > .flabel');
    const old = lab && lab.querySelector('.delta');
    if (r.step) {  // the helper's step and the file it wrote (a metric's declaration, a followed call site)
      const rc = { step: r.step, n: r.stepN, file: r.file || (f.at && f.at.path) || sel.path };
      pushRev(revKey(sel, f), rc); saveRev();
      if (old) old.remove();
      if (lab) lab.appendChild(deltaButton(rc));
    }
    // The write landed: the row takes the selection colour for a moment, the one authored motion on the page.
    row.classList.add('changed'); row.classList.remove('landed'); void row.offsetWidth; row.classList.add('landed');
    reviewAt = 0;
    // Slice 7 steps 7–8: drawn again from the files as they are now. So is a row drawn while this was being written.
    if ((f.insert || f.origin || !row.isConnected) && fieldsFor === sel.key) {
      await readAgain(sel);
      const again = [...$('fields').querySelectorAll('.field')].find(n => n.dataset.label === f.label);
      const res2 = again && again.querySelector(':scope > .result');
      if (res2 && text) { res2.replaceChildren(icon('check')); res2.appendChild(richText(el('span'), text)); res2.className = 'result ok'; }
    }
  }
}

function busy(input) {
  const row = input.closest('.field');
  if (!row.classList.contains('writing')) return false;
  if (row.classList.contains('writing')) { row.classList.add('nudge'); setTimeout(() => row.classList.remove('nudge'), 600); }
  return true;
}

// ---------------------------------------------------------------------------------------------------- drag (plan step 15)

// Drag a field's name left or right: the value follows the hand through the override, at most once a frame, and only the
// views that read it redraw. Every way a drag can end (up, cancel, lost capture, buttons gone, blur) ends it once; the
// release writes the file through the normal edit. A drag whose release never reaches us is cleared by the helper at 5 s.
let dragging = null;
function scrub(label, input, sel, f) {
  label.classList.add('scrub');
  label.insertBefore(icon('drag', 'grip'), label.firstChild);
  label.title = 'Drag left or right; let go to write the file';
  const row = label.parentElement;
  if (!scrub.hinted) {  // said once per view
    scrub.hinted = true;
    setTimeout(() => row.appendChild(el('div', 'hint', 'Drag the name (↔) left or right: the app follows your hand. Let go to write the file.')));
  }
  const toks = Object.entries(f.optionValues || {}).map(([value, num]) => ({ value, num })).sort((a, b) => a.num - b.num);
  label.addEventListener('pointerdown', e => {
    if (dragging && performance.now() - dragging.t0 > 60000) dragging = null;  // a drag that never ended can't block the next
    if (e.button !== 0 || dragging || busy(input) || e.target.closest('.delta')) return;
    e.preventDefault();
    if (applyTyped(input)) return;  // a click on the name leaves the field; a drag would start from the value before it
    typed().forEach(applyTyped);  // the press is kept from moving focus, so another field isn't told it was left
    const x0 = e.clientX, i0 = Math.max(0, toks.findIndex(t => t.value === f.old)), n0 = f.liveValue;
    const d = dragging = { input, cur: null, queued: null, ended: false, t0: performance.now() };
    try { label.setPointerCapture(e.pointerId); } catch (err) { /* the window-level listeners still end it */ }
    const pick = dx => toks.length ? toks[Math.max(0, Math.min(toks.length - 1, i0 + Math.round(dx / 14)))]
      : { value: String(Math.round(n0 + dx / 4)), num: Math.round(n0 + dx / 4) };
    const flush = () => {
      if (d.queued && !d.ended) { api('/api/live', { values: { [f.liveKey]: d.queued.num } }); d.queued = null; }
    };
    const move = ev => {
      if (d.ended) return;
      if (ev.buttons === 0) { end('the button was already up'); return; }
      const v = pick(ev.clientX - x0);
      if (d.cur && v.value === d.cur.value) return;
      d.cur = v; d.queued = v; input.value = v.value;
      if (input.markOption) input.markOption(v.value);
      requestAnimationFrame(flush);
    };
    const handlers = [['pointermove', move], ['pointerup', () => end('up')], ['pointercancel', () => end('cancel')],
      ['lostpointercapture', () => end('lost capture')], ['blur', () => end('blur')], ['mouseup', () => end('up')]];
    handlers.forEach(([n, fn]) => (n === 'lostpointercapture' ? label : window).addEventListener(n, fn, true));
    function end(why) {
      if (d.ended) return;
      d.ended = true; dragging = null;
      handlers.forEach(([n, fn]) => (n === 'lostpointercapture' ? label : window).removeEventListener(n, fn, true));
      if (!d.cur || d.cur.value === f.old) {
        input.value = f.old;
        if (input.markOption) input.markOption();
        api('/api/dragged', { keys: [f.liveKey], end: true, why: 'no change' });
        return;
      }
      input.value = d.cur.value;
      submit(sel, f, input);
    }
  });
}

function addLine(text, cls) { landed.unshift({ text, cls }); drawLanded(); toast(text, cls); say(text); }  // said once, by the live region
function drawLanded() {
  const L = $('landed'); L.replaceChildren(); L.className = 'fold-body small log';  // fold-body: the Write log tile folds it (#22 §7)
  if (!landed.length) { L.className = 'fold-body muted small log'; L.textContent = 'Nothing yet.'; return; }
  landed.slice(0, 20).forEach(l => L.appendChild(richText(el('div', 'line ' + (l.cls || '')), l.text)));
}

// ---------------------------------------------------------------------------------------------------- notices (plan step 14)

let noticesKey = '';
const autoGone = new Set();
function drawNotices() {
  const list = (helper && helper.notices) || [];
  const k = JSON.stringify(list.map(n => [n.id, n.text])) + (helper && helper.rebuilding ? 'R' : '') + (helper && helper.turnBusy ? 'T' : '') +
    (helper && helper.undo && helper.undo.can ? 'U' + helper.undo.step : '');
  if (k === noticesKey) return;
  noticesKey = k;
  const box = $('notices'); box.replaceChildren(); box.hidden = !list.length;
  for (const n of list) {
    const d = el('div', 'notice ' + n.kind);
    d.setAttribute('role', ['rebuild', 'branch', 'rebuild-failed', 'real-data-stuck', 'rejected', 'crashed', 'unexpected'].includes(n.kind) ? 'alert' : 'status');
    d.appendChild(richText(el('div', 'ntext'), n.text));
    // A success says itself and goes: "Rebuilt…" leaves after 6 s (Dismiss stays for the reader who wants it gone sooner).
    if (n.kind === 'rebuilt' && !autoGone.has(n.id)) { autoGone.add(n.id); setTimeout(async () => { await api('/api/dismiss', { id: n.id }); poll(); }, 6000); }
    if (n.files && n.files.length) d.appendChild(el('div', 'muted small', n.files.join(', ')));
    const buttons = el('div', 'walk');
    if (n.rebuild && !(helper && helper.rebuilding)) {
      const b = el('button', 'primary', 'Rebuild');
      // F8 (slice 3): no Rebuild while Claude's turn is open or closing; it comes back when the turn closes.
      b.disabled = !!(helper && helper.turnBusy);
      if (b.disabled) { b.title = helper.rebuildBlocked; d.appendChild(el('div', 'muted small', helper.rebuildBlocked)); }
      b.addEventListener('click', async () => { b.disabled = true; await api('/api/rebuild'); poll(); });
      buttons.appendChild(b);
    }
    if (n.realAgain) {  // slice 3 step 9: a step-back offers the confirm again
      const b = el('button', null, 'Use real data again…');
      b.addEventListener('click', () => openRealConfirm('/api/real-data-confirm'));
      buttons.appendChild(b);
    }
    if (['rejected', 'crashed', 'unexpected'].includes(n.kind) && helper && helper.undo && helper.undo.can) {
      // Slice 6 step 5: §8.2's way out of a failed change is Undo.
      const b = el('button', null, 'Undo last step');  // final (round 3)
      b.addEventListener('click', () => undoLast(b));
      buttons.appendChild(b);
    }
    if (!['rebuild', 'branch', 'rebuilding'].includes(n.kind)) {
      const x = el('button', null, 'Dismiss');
      x.addEventListener('click', async () => { await api('/api/dismiss', { id: n.id }); poll(); });
      buttons.appendChild(x);
    }
    if (buttons.children.length) d.appendChild(buttons);
    box.appendChild(d);
  }
}

// ---------------------------------------------------------------------------------------------------- data line (slice 3)

// One line at a time: "Starting on a copy…", then `copy-not-confirmed` after 15 s, then the copy line once the check after
// launch has seen the private file. A copy that failed on a first Run shows its reason and `Try again` (nothing launched).
// `cancelledHoldAt` is the `time` of the held start the user cancelled, so a later one asks again in the same page.
let dataKey = '', realConfirm = null, realResult = null, cancelledHoldAt = null;

// The iCloud hold: asked once per app (cloud.json); `Start anyway` stores the answer and runs again. That run is a Rebuild,
// which the helper refuses while a turn is open, and `/swift-live-edit:run` opens this page inside one, so the button waits.
function cloudHold(sentence, heldAt) {
  const d = el('div', 'hold');
  const cancelled = cancelledHoldAt === heldAt;
  d.appendChild(el('div', null, cancelled ? 'Not started.' : sentence));
  if (cancelled) return d;
  const w = el('div', 'walk');
  const cancel = el('button', null, 'Cancel');
  cancel.addEventListener('click', () => { cancelledHoldAt = heldAt; dataKey = ''; drawData(); });
  const go = el('button', 'primary', 'Start anyway');
  go.disabled = !!helper.turnBusy;
  go.addEventListener('click', async () => { go.disabled = true; await api('/api/cloud-start'); await api('/api/rebuild'); poll(); });
  w.appendChild(cancel); w.appendChild(go); d.appendChild(w);
  if (go.disabled) d.appendChild(el('div', null, 'Claude is working. Press Start anyway after it finishes.'));
  return d;
}

// The real-data confirm (spec 8.5): the text and the resolved path from the helper, `Cancel` / `Run on real data`.
async function openRealConfirm(route) {
  const r = await api(route);
  realResult = null;
  realConfirm = r.ok ? r : null;
  if (!r.ok) realResult = { bad: true, text: r.sentence || r.error };
  dataKey = ''; drawData();
}
function drawRealConfirm(box) {
  const c = el('div', 'confirm');
  c.appendChild(el('div', null, realConfirm.text));
  const w = el('div', 'walk');
  const cancel = el('button', null, 'Cancel');
  cancel.addEventListener('click', () => { realConfirm = null; dataKey = ''; drawData(); });
  const go = el('button', 'primary', 'Run on real data');
  go.addEventListener('click', async () => {
    go.disabled = cancel.disabled = true;
    const r = await api('/api/real-data-start');
    realConfirm = null;
    realResult = r.ok ? null : { bad: true, text: r.sentence || r.error };
    dataKey = ''; poll();
  });
  w.appendChild(cancel); w.appendChild(go); c.appendChild(w);
  box.appendChild(c);
}

function drawData() {
  const d = (helper && helper.data) || {};
  const last = helper && helper.setup && helper.setup.last;
  const failed = last && !last.ok && last.refusal && !(helper.setup && helper.setup.running) ? last.refusal : null;
  const refusal = !helper.app ? failed : null;
  // `/swift-live-edit:run` again while an app from an earlier start is up can be held too: that app's data line stays, below.
  const hold = failed && failed.id === 'cloud-store' ? failed : null;
  const k = JSON.stringify([d, refusal, hold, failed && last.time, !!(helper && helper.turnBusy), !!(helper && helper.rebuilding),
    realConfirm, realResult, cancelledHoldAt]);
  if (k === dataKey) return;
  dataKey = k;
  // The Data cell says which data the app runs on; real data turns the whole panel amber.
  const real = d.colour === 'real';
  document.body.classList.toggle('real', real);
  // PR4b and PR4e: final (round 10)
  const DATA_CELL = { 'copy-mode': 'Copy of data', 'starting-on-copy': 'Starting on a copy…', 'copy-not-confirmed': 'Copy not confirmed',
    'no-data-file': 'No data', 'none-declared': 'No data files' };
  $('chipDataText').textContent = refusal ? 'Not started' : real ? 'Real data' : DATA_CELL[d.id] || (d.text ? 'Data' : '…');
  $('chipData').dataset.state = refusal || d.id === 'copy-not-confirmed' ? 'bad' : real ? 'real' : '';
  if (refusal || (hold && cancelledHoldAt !== last.time) || realConfirm || realResult) openDrawer('data', true);
  const box = $('dataLine'); box.replaceChildren();
  if (refusal && !hold) {
    box.className = 'small bad';
    box.appendChild(el('div', null, refusal.sentence));
    if ((refusal.buttons || []).includes('Try again')) {
      const b = el('button', 'primary', 'Try again');
      b.addEventListener('click', async () => { b.disabled = true; await api('/api/rebuild'); poll(); });
      box.appendChild(el('div', 'walk')).appendChild(b);
    }
    return;
  }
  box.className = refusal ? 'small' : d.colour === 'real' ? 'small real' : 'muted small';
  if (hold) box.appendChild(cloudHold(hold.sentence, last.time));
  if (refusal || !d.text) return;
  box.appendChild(el('div', null, d.text));
  if (d.shared) box.appendChild(el('div', null, d.shared));
  if (d.note) box.appendChild(el('div', null, d.note));
  if (d.buttons && d.buttons.length) {
    const w = el('div', 'walk');
    for (const b of d.buttons) {
      const btn = el('button', null, b.label);
      btn.disabled = !b.enabled;
      if (b.title) btn.title = b.title;
      if (b.route) btn.addEventListener('click', async () => { btn.disabled = true; await api(b.route); poll(); });
      if (b.confirm) btn.addEventListener('click', () => openRealConfirm(b.confirm));
      w.appendChild(btn);
    }
    box.appendChild(w);
  }
  if (d.codeNote) box.appendChild(el('div', null, d.codeNote));
  if (d.realNote) box.appendChild(el('div', null, d.realNote));  // H2: no real data on a container app
  if (d.blocked) box.appendChild(el('div', null, d.blocked));
  if (realConfirm) drawRealConfirm(box);
  if (realResult) box.appendChild(el('div', realResult.bad ? 'bad' : null, realResult.text));
}

// ---------------------------------------------------------------------------------------------------- In the app (plan 8 step 17)

// The tile under the hero: a crop of the helper's latest picture of the app's window around the selection, its visible part
// outlined. The page asks only the helper (`/api/tile`), one request at a time, and gets the PNG only when it lacks that
// picture (`have`); the helper decides when the app takes one (rule 48).
const TILE_LINES = {
  hidden: 'The app’s window is hidden. This is the last picture taken.',  // final (round 8)
  scrolled: 'This view is scrolled out of sight.',  // final (round 8)
  off: 'Pictures are off for this app.',  // final (round 8)
  empty: 'The picture came back empty, so only the size is shown.',  // final (round 8)
};
const tile = { have: null, url: null, empty: false, asking: false, ans: null };

// Points in (the view's rect and its visible part, the window's size), picture pixels out (× scale). About three times the
// view around it, never narrower than the tile (at most one CSS px per point), clamped to the window. `zoom` is CSS px per
// picture px, `view` the crop's size on the page, `line` the outline's width in CSS px. No visible part: no outline.
function tileCrop(rect, visible, scale, windowSize, tileWidth, tileHeight = 120) {
  if (!rect || !windowSize) return null;
  const s = scale || 1, [W, H] = windowSize, a = tileWidth / tileHeight;
  const [fx, fy, fw, fh] = visible || rect;
  const w = Math.min(Math.max(3 * fw, 3 * fh * a, tileWidth), W), h = Math.min(w / a, H);
  const x = Math.max(0, Math.min(fx + fw / 2 - w / 2, W - w)), y = Math.max(0, Math.min(fy + fh / 2 - h / 2, H - h));
  let outline = null;
  if (visible) {
    const ox = Math.max(0, visible[0] - x), oy = Math.max(0, visible[1] - y);
    const ow = Math.min(w, visible[0] + visible[2] - x) - ox, oh = Math.min(h, visible[1] + visible[3] - y) - oy;
    if (ow > 0 && oh > 0) outline = [ox, oy, ow, oh].map(v => v * s);
  }
  const zp = Math.min(tileWidth / w, tileHeight / h);
  return { crop: [x, y, w, h].map(v => v * s), outline, zoom: zp / s, view: [w * zp, h * zp], line: 2 };
}

function sizeLine(rect) {
  const [x, y, w, h] = rect.map(Math.round);
  return `${w} × ${h} at ${x}, ${y}`;  // final (round 8)
}

// K2: a picture that came back all one colour (glass can) is a finding, so it gets its own line.
function blankPicture(img) {
  const n = 32, c = document.createElement('canvas'); c.width = n; c.height = n;
  const g = c.getContext('2d', { willReadFrequently: true });
  if (!g) return false;
  g.drawImage(img, 0, 0, n, n);
  const d = g.getImageData(0, 0, n, n).data;
  for (let i = 4; i < d.length; i += 4) {
    if (d[i + 3] === 0 && d[3] === 0) continue;
    for (let k = 0; k < 4; k++) if (Math.abs(d[i + k] - d[k]) > 2) return false;
  }
  return true;
}

function dropPicture() {
  if (tile.url) URL.revokeObjectURL(tile.url);
  tile.url = null; tile.have = null; tile.empty = false;
}

async function pollTile() {
  if (tile.asking) return;
  tile.asking = true;
  try {
    const r = await api('/api/tile', { png: true, have: tile.have });
    if (r && r.ok) {
      if (!r.picture) dropPicture();
      else if (r.png) {
        const url = URL.createObjectURL(new Blob([Uint8Array.from(atob(r.png), c => c.charCodeAt(0))], { type: 'image/png' }));
        const img = new Image(); img.src = url;
        await img.decode().catch(() => null);
        dropPicture();
        tile.url = url; tile.have = r.picture.id; tile.empty = img.naturalWidth > 0 && blankPicture(img);
      }
      tile.ans = r;
    }
  } catch (e) { /* the next poll asks again */ } finally { tile.asking = false; }
  drawTile();
}

function drawTile() {
  const s = state, sel = s && s.selected, box = $('appTile');
  box.hidden = !sel;
  if (!sel) return;
  $('appSize').textContent = sizeLine(sel.rect);
  // Until /api/tile first answers, the tile doesn't know the app's setting: no well and no line (code review, step 21).
  const known = !!tile.ans, r = tile.ans || {}, p = r.picture;
  const off = r.pictures === false, empty = !off && tile.empty && !!tile.url;
  const hidden = s.windowVisible === false, visible = 'visible' in sel ? sel.visible : sel.rect;
  // With pictures off (the default since step 20), a view out of sight still says so (step 19).
  const line = !known ? '' : off ? (visible === null ? TILE_LINES.scrolled : TILE_LINES.off) : empty ? TILE_LINES.empty
    : hidden ? TILE_LINES.hidden : visible === null ? TILE_LINES.scrolled : '';
  $('appNote').textContent = line; $('appNote').hidden = !line;
  const pic = $('appPic'), img = $('appImg'), out = $('appOutline'), crop = $('appCrop');
  const kind = heroKind.key === sel.key ? heroKind.kind : kindOf(sel.name);
  const alt = `Around ${sel.name}${sel.text ? ' ' + sel.text : ''} in the app’s window${kind ? ` (${kind})` : ''}`;  // final (round 8)
  img.alt = alt; $('appDesc').textContent = alt;  // the button is named for retaking; the picture's description rides on it
  pic.hidden = !known || off || empty;
  pic.classList.toggle('dim', hidden);
  const c = !pic.hidden && pic.clientWidth > 0 && tile.url && p && tileCrop(sel.rect, visible, p.scale, s.windowSize || p.points, pic.clientWidth, pic.clientHeight);
  crop.hidden = !c;  // first load: the empty well at the picture's height
  if (!c) return;
  if (img.getAttribute('src') !== tile.url) img.src = tile.url;
  const px = v => `${v}px`;
  crop.style.width = px(c.view[0]); crop.style.height = px(c.view[1]);
  img.style.width = px((p.size && p.size[0] || img.naturalWidth) * c.zoom);
  img.style.left = px(-c.crop[0] * c.zoom); img.style.top = px(-c.crop[1] * c.zoom);
  out.hidden = !c.outline;
  if (c.outline) {
    const [ox, oy, ow, oh] = c.outline.map(v => v * c.zoom);
    out.style.left = px(ox); out.style.top = px(oy); out.style.width = px(ow); out.style.height = px(oh);
  }
}

// The picture's <img> is made here, with its src, so the markup never holds an image with none.
$('appCrop').prepend(Object.assign(document.createElement('img'), { id: 'appImg', alt: '' }));
$('appPic').addEventListener('click', () => { api('/api/tile', { retake: true }).catch(() => null); });
bindFold($('appTile'), 'inapp', true);

// ---------------------------------------------------------------------------------------------------- polling

async function poll() {
  try {
    helper = await api('/api/state', KINDS ? {} : { kinds: true });
    if (helper.kinds && !KINDS) { KINDS = helper.kinds; rowsVersion = -1; }  // the layers draw again, with their glyphs
    if (!helper.ok) { document.body.classList.add('stale'); setStatus(helper.error !== 'key missing or wrong' ? (helper.error || 'Helper error') : hadLink ? 'This page’s link expired. Ask Claude to reopen it.' : NO_LINK, 'bad'); return; }
    drawNotices();
    if (helper.rebuilding) setStatus('The app is closed while it rebuilds. This page reconnects by itself.', 'muted');
    else if (helper.setup && helper.setup.running) setStatus('Setting up… ' + (helper.setup.lines.slice(-1)[0] || ''), 'muted');
    else if (helper.app) setStatus('App connected', 'ok');
    else setStatus('App not connected', 'bad');
    document.body.classList.toggle('stale', !helper.app);
    drawData();
    drawTurn();
    drawAsk();
    drawUndo();
    drawDone();
    pollReview();
    $('tokenLine').textContent = helper.tokens || '';
    if (helper.session) {
      $('sessionLine').textContent = helper.session.text; $('sessionLine').className = 'small ' + (helper.session.connected ? '' : 'muted');
      const t = helper.turn || {};
      $('chipClaudeText').textContent = t.state === 'open' ? 'Working' : t.state === 'closing' ? 'Applying' : helper.session.connected ? helper.session.session : 'No session';
      $('chipClaude').dataset.state = t.state === 'open' || t.state === 'closing' ? 'busy' : helper.session.connected ? '' : 'off';
    }
    if (helper.app && helper.appPid !== lastPid) {
      restartedNote = lastPid !== null; lastPid = helper.appPid; rowsVersion = -1; fieldsFor = undefined;
    }
    if (helper.lines) { landed = helper.lines.map(l => ({ text: l.text, cls: l.ok ? 'ok' : 'bad' })); drawLanded(); }
    if (helper.app) { const s = await insp('state'); if (s && s.selected) { restartedNote = false; pollTile(); } }
  } catch (e) { setStatus('The helper isn’t answering. Run /swift-live-edit:run again.', 'bad'); }
}

// ---------------------------------------------------------------------------------------------------- images (slice 2 step 9, slice 6 step 4)

const imageCache = new Map();  // run/name → blob URL; names start again after Done, under a new run id
let imageRun = '';
async function imageURL(name) {
  const key = `${imageRun}/${name}`;
  if (!imageCache.has(key)) {
    const r = await api('/api/image', { name });
    // a blob URL: the page's policy allows images from blob: only (no data: URLs)
    imageCache.set(key, r.ok ? URL.createObjectURL(new Blob([Uint8Array.from(atob(r.png), c => c.charCodeAt(0))], { type: 'image/png' })) : null);
  }
  return imageCache.get(key);
}
// Slice 8 step 6 (#22 §2): a screen's Before and After side by side, each a small tile; under them one line, the type on the
// left and "N other places use this" on the right (muted while it's counted). The notices sit inside the pair.
async function drawPair(box, s) {
  const sec = el('section', 'pairbox'); sec.setAttribute('aria-label', s.screen); box.append(sec);
  sec.append(el('h3', 'pscreen', s.screen));
  const row = el('div', 'pair'); sec.append(row);
  for (const [label, img] of [['Before', s.before], ['After', s.after]]) {
    const fig = el('figure', 'shot');
    fig.append(el('figcaption', null, label));
    if (img) {
      const im = document.createElement('img'); im.alt = `${label}: ${s.screen}`;
      im.src = await imageURL(img.name) || ''; fig.append(im);
    } else fig.append(el('p', 'noimg', 'No image'));
    if (label === 'Before' && s.notice) fig.append(el('p', 'pnote', s.notice));
    row.append(fig);
  }
  for (const o of s.others || []) {
    const line = el('p', 'pline' + (o.state === 'ready' ? '' : ' pending'));
    if (o.type) line.append(el('span', 'ptype', o.type));
    line.append(el('span', 'pothers', o.text));
    sec.append(line);
  }
}

// ---------------------------------------------------------------------------------------------------- review (slice 6 step 3)

// The session's files with their +/− counts and, under each, the session's own edit lines; then the files changed but not by
// an edit in this session; the raw diff of a file on request (shown as text, never sent anywhere). Read every few seconds.
const REVIEW_EVERY_MS = 3000;
let reviewAt = 0, reviewDrawn = '', reviewOpen = new Set();
async function pollReview() {
  if (Date.now() - reviewAt < REVIEW_EVERY_MS) return;
  reviewAt = Date.now();
  let r;
  try { r = await api('/api/review'); } catch (e) { return; }
  const sig = JSON.stringify(r);
  if (sig === reviewDrawn) return;
  reviewDrawn = sig;
  drawReview(r);
}
// Slice 8 step 6 (#22 §3, §6): a session file is a folding tile, open by default and remembered once folded. Its line is the
// path (dir/ and the file name in bold), +/− and Show diff; the diff opens under the lines, as before. A file changed outside
// the session's edits is a dashed tile with the same line and no edit lines, so nothing under it folds.
// Step 11 (frames 16 and 17): the line shows the file's own folder and its name; the folders above are read out and shown
// on hover, so the whole path is still there.
function pathParts(file) {
  const i = file.lastIndexOf('/'), j = i > 0 ? file.lastIndexOf('/', i - 1) : -1, box = el('span', 'fpath');
  box.title = file;
  if (j >= 0) box.append(el('span', 'sr', file.slice(0, j + 1)));
  if (i >= 0) { const d = el('span', 'fdir'); withPathBreaks(d, file.slice(j + 1, i + 1)); box.append(d, document.createElement('wbr')); }
  box.append(el('span', 'fbase', file.slice(i + 1)));
  return box;
}
function countsOf(f) {
  const c = el('span', 'counts');
  if (f.added == null) c.textContent = 'binary';
  else { c.append(el('span', 'add', `+${f.added}`), el('span', 'del', `−${f.removed}`)); if (f.new) c.append(el('span', 'new', 'new')); }
  return c;
}
// Step 11 (the user, frames 16 and 17): Show diff in the hunk's colours. A removed line on --diff-del-wash with −, an added one on
// --diff-add-wash with +, the rest as context and each @@ quiet; git's header lines before the first @@ go, the file is
// named above. Text only (el sets textContent), so the code is shown escaped.
function diffLines(pre, text) {
  pre.replaceChildren();
  const all = text.replace(/\n$/, '').split('\n');  // git's last newline is not a line
  const at = all.findIndex(t => t.startsWith('@@'));
  const rows = at < 0 ? [] : all.slice(at).map(t => {
    const kind = t.startsWith('@@') || t.startsWith('\\') ? 'dat' : t.startsWith('+') ? 'dadd' : t.startsWith('-') ? 'ddel' : 'dctx';
    return { kind, code: kind === 'dat' ? t.replace(/^\\ /, '') : t.slice(1) };
  });
  // The indent every code line shares goes, as in a hunk, so the code starts at the left at 450.
  const lead = t => /^[ \t]*/.exec(t)[0];
  const code = rows.filter(r => r.kind !== 'dat' && r.code.trim()).map(r => r.code);
  let common = code.length ? lead(code[0]) : '';
  for (const t of code) { const w = lead(t); let i = 0; while (i < common.length && i < w.length && common[i] === w[i]) i++; common = common.slice(0, i); }
  for (const r of rows) {
    const row = el('div', 'dl ' + r.kind), c = r.kind !== 'dat' && r.code.startsWith(common) ? r.code.slice(common.length) : r.code;
    row.append(el('span', 'hmark', r.kind === 'dadd' ? '+' : r.kind === 'ddel' ? '−' : ''), el('span', 'hcode', c));
    pre.append(row);
  }
}
function fileRow(f, withLines) {
  const box = el('section', 'tile rfile' + (withLines ? ' fold' : ' outfile')); box.dataset.file = f.file;
  const id = 'rf' + (fileRow.n = (fileRow.n || 0) + 1);
  let head;
  if (withLines) {
    head = el('button', 'fold-head'); head.type = 'button';
    head.setAttribute('aria-expanded', 'true'); head.setAttribute('aria-controls', id);
    head.append(icon('chev', 'disc'));
  } else head = el('div', 'fold-head');
  head.append(pathParts(f.file), countsOf(f));
  const btn = el('button', 'showdiff', reviewOpen.has(f.file) ? 'Hide diff' : 'Show diff');  // final (round 3)
  btn.type = 'button'; btn.setAttribute('aria-expanded', reviewOpen.has(f.file) ? 'true' : 'false');
  const pre = el('pre', 'small rdiff'); pre.hidden = !reviewOpen.has(f.file);
  pre.id = id + 'd'; btn.setAttribute('aria-controls', pre.id);  // step 11 (names and roles on the trial): the button names what it opens
  const load = async () => {
    pre.textContent = '…';
    const d = await api('/api/review/diff', { file: f.file });
    if (!d.ok) { pre.textContent = d.error; return; }  // textContent: shown escaped
    diffLines(pre, d.diff + (d.cut ? '\n\\ … (cut here)' : ''));
  };
  btn.onclick = () => {
    const open = !reviewOpen.has(f.file);
    if (open) reviewOpen.add(f.file); else reviewOpen.delete(f.file);
    btn.textContent = open ? 'Hide diff' : 'Show diff'; btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    pre.hidden = !open; if (open) load();
  };
  box.append(head, btn);
  if (withLines) {
    const body = el('div', 'fold-body rlines'); body.id = id;
    for (const l of f.lines || []) body.append(editLine(l));
    box.append(body);
    bindFold(box, 'file:' + f.file, true);
  }
  if (reviewOpen.has(f.file)) load();  // still open after a redraw: read it again
  box.append(pre);
  return box;
}
// #22 §4: an edit line as parts: who made it (named "You" or "Claude"), the label, `from` → `to` as chips, :line and Δ{step}.
// A line without the fields (Claude's counted changes, a new or deleted file) keeps its words; "Also changed outside this
// session's edits" is a muted last line with no icon.
function editLine(l) {
  const by = l.by || '';
  const line = el('div', 'rline ' + by);
  if (l.step != null) line.dataset.step = l.step;
  if (by === 'outside' || by === 'earlier') { line.append(el('span', 'rtext', l.text)); return line; }  // slice 9 step 6: an earlier run, folded
  const who = by === 'claude' ? 'Claude' : by === 'hand' ? 'You' : '';
  const mark = el('span', 'by ' + by);
  if (who) { mark.setAttribute('role', 'img'); mark.setAttribute('aria-label', who); mark.title = who; mark.append(icon(by === 'claude' ? 'by-claude' : 'by-hand')); }
  const parts = el('span', 'rparts');
  if (l.from != null && l.to != null) {
    if (l.field) parts.append(el('span', 'rlabel', l.field));
    parts.append(el('code', 'chip', l.from), el('span', 'arrow', '→'), el('code', 'chip to', l.to));  // step 11: the new value marked, frame 17
    const via = /, through `([^`]+)`/.exec(l.text || '');
    if (via) parts.append(el('span', 'rvia', `through ${via[1]}`));
  } else if (l.hunk) parts.append(hunkBlock(l.hunk));
  else {
    // Inside the file's own tile the leading `file:line` is said already (the path above, :line on the right).
    const t = (l.text || '').replace(/,? by (hand|Claude)\.?$/, '').replace(/^`[^`]+`:? /, '');
    richText(parts, t.charAt(0).toUpperCase() + t.slice(1));
  }
  line.append(mark, parts);
  if (l.line) line.append(el('span', 'rat', ':' + l.line));
  if (l.step != null) { const n = l.n ?? l.step; const d = el('span', 'stepn', 'Δ' + n); d.title = `Step ${n}`; line.append(d); }
  return line;
}
// Slice 8 step 7 (#22 §5): a Claude change of up to 6 and 6 lines comes with the lines themselves. They're drawn as code:
// removed on --bad-wash, added on --ok-wash, each block marked − or + (read out as minus and plus). The indent all of them
// share goes, so a deep change still reads at 301 pt; what's left, tabs included, is kept as written.
function hunkBlock(h) {
  const box = el('div', 'hunk');
  const all = [...(h.removed || []), ...(h.added || [])].filter(t => t.trim());
  const lead = t => /^[ \t]*/.exec(t)[0];
  let common = all.length ? lead(all[0]) : '';
  for (const t of all) { const w = lead(t); let i = 0; while (i < common.length && i < w.length && common[i] === w[i]) i++; common = common.slice(0, i); }
  for (const [cls, mark, lines] of [['hdel', '−', h.removed || []], ['hadd', '+', h.added || []]]) {
    if (!lines.length) continue;
    const side = el('div', cls);
    side.append(el('span', 'hmark', mark), el('span', 'hcode', lines.map(t => t.startsWith(common) ? t.slice(common.length) : t).join('\n')));
    box.append(side);
  }
  return box;
}
// #22 §1: the hero. "N files changed", "N steps" with the session's +n and −n; Undo last step on the right, and why not under
// the counts. With nothing changed, only "This session" and the empty sentence.
const plural2 = (n, one, many) => `${n} ${n === 1 ? one : many}`;
function drawHero(files) {
  const steps = new Set();
  let add = 0, del = 0;
  for (const f of files) {
    add += f.added || 0; del += f.removed || 0;
    for (const l of f.lines || []) if (l.by !== 'outside' && l.step != null) steps.add(l.step);
  }
  const any = files.length > 0;
  $('changesTitle').hidden = !any; $('changesCounts').hidden = !any;
  $('changesTitle').textContent = plural2(files.length, 'file changed', 'files changed');  // final (round 7)
  $('stepCount').textContent = plural2(steps.size, 'step', 'steps');  // final (round 7)
  $('addCount').textContent = `+${add}`; $('delCount').textContent = `−${del}`;
}
function drawReview(r) {
  const files = r.files || [], drift = r.drift || [];
  // Panel redesign: Changes is a tab, so it is always there; empty, it says what will show up in it.
  // Rev counts the session's steps that changed something; a receipt whose step is no longer among them (undone, or
  // committed by Done) goes, and the rows are read again so no stale Δ stays on screen.
  if (r.ok && Array.isArray(r.steps)) {
    const live = new Set(r.steps.map(st => st.id));
    changesTotal = r.steps.filter(st => (st.lines || []).length || (st.files || []).length).length;
    if (dropRev(step => !live.has(step))) { saveRev(); fieldsFor = undefined; }
  } else changesTotal = files.reduce((n, f) => n + (f.lines || []).filter(l => l.by !== 'outside').length, 0);
  drawRev();
  drawHero(files);
  $('reviewEmpty').hidden = !!(files.length || drift.length || r.error);
  commitable = !!(files.length || drift.length);
  $('doneBtn').textContent = files.length ? `Commit ${files.length} file${files.length > 1 ? 's' : ''}…` : 'Commit…';
  drawDock();
  const fb = $('reviewFiles'); fb.textContent = '';
  for (const f of files) fb.append(fileRow(f, true));
  const db = $('reviewDrift'); db.textContent = '';
  if (drift.length) {
    db.append(el('h3', 'subh', r.driftTitle));
    for (const f of drift) db.append(fileRow(f, false));
  }
  $('reviewNote').textContent = r.ok ? '' : (r.error || '');
  drawScreens(r);
}
// Slice 6 step 5: Undo takes back the last step (a hand edit, or a whole Claude turn); one step deep.
function drawUndo() {
  const u = (helper && helper.undo) || {};
  $('undoBtn').hidden = !u.can;
  $('undoBtn').title = u.can ? `Takes back: ${(u.files || []).join(', ')}` : '';
  $('undoWhy').textContent = u.can ? '' : (u.why || '');
}
async function undoLast(btn) {
  btn.disabled = true;
  await allWritten();  // the last step is the one just typed, once it's in the file
  let r;
  try { r = await moveRows(api('/api/undo')); } catch (e) { r = { ok: false, error: "The helper didn't answer" }; }
  btn.disabled = false;
  addLine(r.ok ? r.line : r.error, r.ok ? 'ok' : 'bad');
  if (r.ok) {
    // Only the receipts of the step Undo took back go, and the rows are read again with the values now in the file.
    dropRev(step => step === r.step);
    saveRev(); fieldsFor = undefined;
  }
  reviewAt = 0; poll();
}
$('undoBtn').addEventListener('click', () => undoLast($('undoBtn')));
bindFold($('activity'), 'writelog', false);  // slice 8 step 6 (#22 §7): the Write log, a folding tile, closed
// Slice 6 step 6: Done. The session's files ticked, the drift group unticked; nothing is committed before the click on Commit.
// Claude makes the commit (the request goes to the pinned session, or Copy as for any request); the helper watches HEAD.
async function openDone() {
  await allWritten();
  let r;
  try { r = await api('/api/done'); } catch (e) { return; }
  const box = $('doneFiles'); box.textContent = '';
  $('doneNote').textContent = r.empty || ''; $('doneNote').hidden = !r.empty;
  // Slice 8 step 8 (#23): round 3's sentence, split into frame 15's branch chip and the note under it.
  const bt = $('doneBranchText'); bt.replaceChildren('Commits on ', el('code', null, r.branch));  // final (round 7)
  $('doneWhy').textContent = 'Claude writes the message, and nothing is pushed.';  // final (round 7)
  const row = (f, drift) => {
    const lab = el('label', 'dfile' + (drift ? ' drift' : ''));
    const cb = el('input'); cb.type = 'checkbox'; cb.checked = f.ticked; cb.value = f.file;
    const n = countsOf(f); n.classList.add('dcount');  // step 11: the diff's green and red, as on Changes
    lab.append(cb, withPathBreaks(el('code', 'dname'), f.file), n);
    box.append(lab);
  };
  for (const f of r.files || []) row(f, false);
  if ((r.drift || []).length) { box.append(el('p', 'dtitle', r.driftTitle)); for (const f of r.drift) row(f, true); }
  $('doneCommit').disabled = !!r.empty;
  sheetOpen = true; drawDock();
  const first = $('doneFiles').querySelector('input'); if (first) first.focus();
}
async function commitDone() {
  const files = [...$('doneFiles').querySelectorAll('input:checked')].map(c => c.value);
  $('doneCommit').disabled = true;
  let r;
  try { r = await api('/api/done/commit', { files }); } catch (e) { r = { ok: false, error: "The helper didn't answer" }; }
  $('doneCommit').disabled = false;
  if (!r.ok) { $('doneNote').textContent = r.error; $('doneNote').hidden = false; return; }
  sheetOpen = false; drawDock();
  if (r.request) { helper.ask = r.request; drawAsk(); }  // not sent: the dock shows it with Copy
  poll();
}
let lastCommitted = null;
function drawDone() {
  const d = helper && helper.done;
  const line = $('doneLine');
  line.hidden = !d;
  if (!d) return;
  line.textContent = d.line;
  if (d.state === 'committed' && d.head && d.head !== lastCommitted) {
    lastCommitted = d.head;
    if (rev.size) { rev.clear(); saveRev(); fieldsFor = undefined; }
  }
  line.className = 'slim small ' + (d.state === 'committed' ? 'ok' : d.state === 'waiting' ? 'muted' : 'bad');
  $('doneBtn').disabled = d.state === 'waiting';
  // Gate 11: Done's request not sent (a Terminal `claude` has no message socket) shows here, beside the line it waits on.
  // Slice 8 step 8: the dock holds both, so the ask's own copy of it steps aside rather than show the request twice.
  const a = helper.ask, notSent = d.state === 'waiting' && a && a.state === 'not-sent' && a.copy;
  $('doneCopy').hidden = !notSent;
  if (notSent) { $('doneCopyNote').textContent = a.text; $('doneCopyText').textContent = a.copy; $('askCopy').hidden = true; $('askState').hidden = true; }
}
// Slice 8 step 8 (#23 §7): the commit sheet belongs to Changes. It stays open, ticks and all, while another tab shows the
// field; only Not now, ×, Esc or a commit closes it. The pill and the done line show only on Changes.
let sheetOpen = false, commitable = false;
function drawDock() {
  const onChanges = tabNow === 'Changes';
  $('commitDock').hidden = !onChanges;
  $('doneBox').hidden = !sheetOpen;
  $('doneBtn').hidden = !commitable || sheetOpen;
  $('compose').hidden = onChanges && sheetOpen;
}
function closeSheet() {
  if (!sheetOpen) return;
  const inSheet = $('doneBox').contains(document.activeElement);
  sheetOpen = false; drawDock();
  if (inSheet) (!$('doneBtn').hidden ? $('doneBtn') : $('askText')).focus();
}
$('doneBtn').addEventListener('click', openDone);
$('doneCommit').addEventListener('click', commitDone);
$('doneClose').addEventListener('click', closeSheet);
$('doneX').addEventListener('click', closeSheet);
$('doneBox').addEventListener('keydown', ev => { if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); closeSheet(); } });
$('doneCopyBtn').addEventListener('click', async () => {
  const text = $('doneCopyText').textContent;
  try { await navigator.clipboard.writeText(text); }
  catch (e) { const r = document.createRange(); r.selectNodeContents($('doneCopyText')); const g = getSelection(); g.removeAllRanges(); g.addRange(r); document.execCommand('copy'); }
  $('doneCopyBtn').textContent = 'Copied';
  setTimeout(() => { $('doneCopyBtn').textContent = 'Copy request'; }, 1500);
});
// Slice 6 step 4: before and after side by side for each edited screen, the notices where §9.7 puts them, and "N other
// places use this" under a screen edited through a component (shown when the count comes; never waited on).
let screensDrawn = '';
function screensNewestFirst(screens) {
  const seq = s => parseInt((((s.after && s.after.name) || (s.before && s.before.name) || '').match(/^\d+/) || ['0'])[0], 10);
  return screens.map((s, i) => [s, i]).sort((a, b) => seq(b[0]) - seq(a[0]) || b[1] - a[1]).map(x => x[0]);
}
async function drawScreens(r) {
  const sig = JSON.stringify([r.run, r.screens, r.notOnView]);
  if (sig === screensDrawn) return;
  imageRun = r.run || '';
  screensDrawn = sig;
  const box = $('reviewScreens'); box.textContent = '';
  // Slice 8 step 6 (#22 §2): newest screen first. The helper lists screens in its own order (a screen edited in an earlier
  // session keeps its old place), so they go by the running number its image names start with ("016-after.png"): the
  // After's, else the Before's; the list's own order, reversed, only breaks ties. From three screens on, only the newest
  // pair shows, and the rest fold under one "N more screens" line, closed by default.
  const list = screensNewestFirst(r.screens || []);
  if (list.length) await drawPair(box, list[0]);
  if (list.length >= 3) {
    const t = foldTile('morescreens', 'moreScreensBody', `${list.length - 1} more screens`);  // final (round 7)
    box.append(t.tile);
    for (const sc of list.slice(1)) await drawPair(t.body, sc);
    bindFold(t.tile, 'screens', false);
  } else for (const sc of list.slice(1)) await drawPair(box, sc);
  $('reviewNotOnView').hidden = !r.notOnView;
  $('reviewNotOnView').textContent = r.notOnView || '';
}

// ---------------------------------------------------------------------------------------------------- the turn (slice 2 step 4)

function files(list) { return `${list.length} file${list.length > 1 ? 's' : ''} (${list.map(r => r.split('/').pop()).join(', ')})`; }
function drawTurn() {
  const t = helper.turn; if (!t) return;
  const held = t.held || [], after = t.after || [], frozen = (t.frozen || [])[0] || [];
  let text = '';
  if (t.state === 'open') text = 'Claude is working. ' + (held.length ? `Held: ${files(held)}. The app shows them when Claude finishes.` : '') +
    (t.signal && t.signal !== 'ok' && held.length ? ' I can\'t tell if Claude stops early, so use Reload now if you stopped it.' : '');
  else if (t.state === 'closing') {
    const now = t.applying && t.applying.files ? ` Now: ${t.applying.files.map(r => r.split('/').pop()).join(', ')}.` : '';
    text = `Claude finished. Applying its changes: ${frozen.length ? files(frozen) : 'the last files'}.${now}` +
      (after.length ? ` Changed since: ${files(after)}, applied next.` : '');
  } else if (held.length) text = `Held: ${files(held)}.`;
  $('turnLine').hidden = !text;
  $('turnLine').classList.toggle('busy', t.state === 'open' || t.state === 'closing');
  $('turnText').textContent = text;
  $('reloadNow').hidden = !(held.length || (t.state === 'closing' && after.length));
}
$('reloadNow').addEventListener('click', async () => { $('reloadNow').disabled = true; try { await api('/api/reload-now'); } finally { $('reloadNow').disabled = false; poll(); } });

// ---------------------------------------------------------------------------------------------------- asking Claude (slice 2 step 8)

let askKind = 'free', askInFlight = false, lastSel = null;
function selWhere(sel) { return sel.path ? `${sel.path}:${sel.line}:${sel.column}` : sel.key; }
function tellSelection(sel) {
  lastSel = sel ? { path: sel.path, line: sel.line, column: sel.column, key: sel.key, name: sel.name } : null;
  api('/api/selected', { selection: lastSel });
}
// Slice 8 step 8 (#23): the About chip leads with the selection's kind glyph; its words are today's, and the file part
// still breaks only after a `/`.
function drawAskSel() {
  const chip = $('askSel'), text = el('span', 'dtext');
  if (lastSel) withPathBreaks(text, `About: ${lastSel.name} at ${selWhere(lastSel)}`);
  else text.textContent = 'Nothing selected: the request goes without a view.';
  const g = lastSel && kindGlyph(kindOf(lastSel.name), lastSel.name);
  if (g) { const box = el('span', 'gbox'); box.append(g); chip.replaceChildren(box, text); } else chip.replaceChildren(text);
}
function prepare(kind, text, rebuild) {
  askKind = kind; const t = $('askText'); t.value = text;
  if (!typed().length) t.focus();  // it can come late, while another field is being typed in
  askRebuild(rebuild);
  // Plan 6 step 8: a placeholder in the draft ("[write the new value here]") is selected, so typing replaces it.
  const ph = text.indexOf('[write ');
  if (ph >= 0) t.setSelectionRange(ph, text.indexOf(']', ph) + 1); else t.setSelectionRange(text.length, text.length);
  t.dispatchEvent(new Event('input'));
}
function drawAsk() {
  drawAskSel();
  const s = helper.session || {};
  $('askTo').textContent = s.connected ? `To: Claude session ${s.session} · ${s.permissionMode || 'mode not known yet'}` : (s.text || 'No Claude session yet');
  const a = helper.ask;
  askInFlight = !!a && ['sending', 'sent', 'working'].includes(a.state);
  $('askSend').disabled = askInFlight || !$('askText').value.trim();
  const st = $('askState');
  st.hidden = !a; if (!a) { $('askCopy').hidden = true; return; }  // slice 8 step 8: a request that has gone takes its Copy box with it
  st.textContent = a.text;
  st.className = 'small ' + ({ done: 'ok', error: 'bad', 'not-sent': 'bad', waiting: 'bad' }[a.state] || 'muted');
  $('askCopy').hidden = !a.copy;
  if (a.copy) $('askCopyText').textContent = a.copy;
}
// Slice 7 step 9: a request rule 40 left to Claude (a new parameter) says by Send that it needs a rebuild, until it's sent,
// emptied or replaced by another prepared request.
function askRebuild(text) {
  let m = $('askRebuild');
  if (!m) { m = el('span', 'rmark'); m.id = 'askRebuild'; document.querySelector('.compose-foot > .keys').before(m); }  // step 8: a --live-well pill by ⌘↩
  m.textContent = text || ''; m.hidden = !text;
  if (text) $('askSend').setAttribute('aria-describedby', 'askRebuild'); else $('askSend').removeAttribute('aria-describedby');
}
$('askSend').addEventListener('click', async () => {
  const text = $('askText').value.trim();
  if (!text || askInFlight) return;
  askInFlight = true; $('askSend').disabled = true;
  try {
    const r = await api('/api/ask', { text, kind: askKind, selection: lastSel });
    if (r.request) { helper.ask = r.request; drawAsk(); }
    else if (r.error) { const st = $('askState'); st.hidden = false; st.textContent = r.error; st.className = 'small bad'; }
    if (r.ok) { $('askText').value = ''; askKind = 'free'; askRebuild(null); syncField(); }
  } finally { poll(); }
});
$('askCopyBtn').addEventListener('click', async () => {
  const text = $('askCopyText').textContent;
  try { await navigator.clipboard.writeText(text); }
  catch (e) { const r = document.createRange(); r.selectNodeContents($('askCopyText')); const g = getSelection(); g.removeAllRanges(); g.addRange(r); document.execCommand('copy'); }
  $('askCopyBtn').textContent = 'Copied';
  setTimeout(() => { $('askCopyBtn').textContent = 'Copy request'; }, 1500);
});

$('up').addEventListener('click', () => insp('up'));
$('show').addEventListener('click', () => insp('show'));
$('down').addEventListener('click', () => insp('down'));
document.addEventListener('keydown', ev => {
  if (!ev.altKey || ['INPUT', 'TEXTAREA', 'SELECT'].includes(ev.target.tagName) || ev.target.isContentEditable) return;
  if (ev.key === 'ArrowUp') { ev.preventDefault(); insp('up'); }
  if (ev.key === 'ArrowDown') { ev.preventDefault(); insp('down'); }
});

// Plan 5 step 18 (spec 7.9, H8): while a field of the panel has focus, the app outlines every drawn, uncovered copy of the
// selected view; blur clears them. Moving from one field to the next keeps them (the clear waits for a focus that may follow).
let outlineClear = null, outlinedKey = null, outlinedGen = null;
$('fields').addEventListener('focusin', ev => {
  if (ev.target.tagName !== 'INPUT' || !fieldsFor) return;
  clearTimeout(outlineClear); outlineClear = null;
  if (outlinedKey === fieldsFor) return;
  outlinedKey = fieldsFor;
  api('/api/app', { cmd: 'insp outline', args: { key: fieldsFor } });
});
$('fields').addEventListener('focusout', ev => {
  if (ev.target.tagName !== 'INPUT') return;
  clearTimeout(outlineClear);
  outlineClear = setTimeout(() => {
    outlineClear = null;
    if (outlinedKey === null) return;
    outlinedKey = null;
    api('/api/app', { cmd: 'insp outline', args: {} });
  }, 150);
});


// ---------------------------------------------------------------------------------------------------- the shell (panel redesign)

// Status cells: App, Data and Claude open their details in one drawer under the row; Rev opens Changes.
let drawerFor = null;
function openDrawer(which, force) {
  if (drawerFor === which && !force) which = null;
  drawerFor = which;
  $('drawer').hidden = !which;
  for (const [w, cell, part] of [['app', 'chipApp', 'drawApp'], ['data', 'chipData', 'drawData'], ['claude', 'chipClaude', 'drawClaude']]) {
    $(part).hidden = w !== which; $(cell).setAttribute('aria-expanded', w === which ? 'true' : 'false');
  }
}
$('chipApp').addEventListener('click', () => openDrawer('app'));
$('chipData').addEventListener('click', () => openDrawer('data'));
$('chipClaude').addEventListener('click', () => openDrawer('claude'));
$('chipRev').addEventListener('click', () => showTab('Changes'));
document.addEventListener('keydown', ev => { if (ev.key === 'Escape' && drawerFor && !realConfirm) openDrawer(null); });
// Slice 8 step 8: Esc closes the commit sheet on Changes too when nothing else has focus (the sheet's own keys catch it first).
document.addEventListener('keydown', ev => {
  if (ev.key !== 'Escape' || ev.defaultPrevented || !sheetOpen || tabNow !== 'Changes' || drawerFor) return;
  const a = document.activeElement;
  if (a && a !== document.body && !$('askBox').contains(a)) return;
  closeSheet(); $('doneBtn').focus();
});
function drawRev() {
  $('chipRevText').textContent = String(changesTotal);
  $('chipRev').title = changesTotal ? `${changesTotal} step${changesTotal > 1 ? 's' : ''} this session` : 'No changes yet';  // final (round 10)
  $('changesCount').hidden = !changesTotal; $('changesCount').textContent = String(changesTotal);
}

// Tabs: Inspect, Layers, Changes. A wide window shows Layers beside Inspect, so its tab goes.
const TABS = ['Inspect', 'Layers', 'Changes'];
let tabNow = 'Inspect';
try { tabNow = sessionStorage.getItem('liveEditTab') || 'Inspect'; } catch (e) { /* default */ }
const wide = matchMedia('(min-width: 760px)');
function showTab(name) {
  if (wide.matches && name === 'Layers') name = 'Inspect';
  tabNow = name;
  try { sessionStorage.setItem('liveEditTab', name); } catch (e) { /* in memory */ }
  for (const t of TABS) {
    const on = t === name, btn = $('tabBtn' + t);
    btn.setAttribute('aria-selected', on ? 'true' : 'false'); btn.tabIndex = on ? 0 : -1;
    $('tab' + t).hidden = !(on || (t === 'Layers' && wide.matches));
  }
  if (name === 'Changes') reviewAt = 0;
  if (!wide.matches) $('tabInspect').parentElement.scrollTop = 0;
  if (name === 'Layers') { revealNext = true; markLayers(); }
  drawDock();
}
for (const t of TABS) $('tabBtn' + t).addEventListener('click', () => showTab(t));
document.querySelector('.tabs').addEventListener('keydown', ev => {
  const shown = TABS.filter(t => !$('tabBtn' + t).hidden), i = shown.indexOf(tabNow);
  if (ev.key !== 'ArrowRight' && ev.key !== 'ArrowLeft') return;
  ev.preventDefault();
  const next = shown[(i + (ev.key === 'ArrowRight' ? 1 : shown.length - 1)) % shown.length];
  showTab(next); $('tabBtn' + next).focus();
});
wide.addEventListener('change', () => { $('tabBtnLayers').hidden = wide.matches; showTab(tabNow); });
$('tabBtnLayers').hidden = wide.matches;
showTab(tabNow);

// The composer: ⌘↩ (or Ctrl↩) sends; the box grows with its text up to a limit.
$('askText').addEventListener('keydown', ev => {
  if (ev.key === 'Enter' && (ev.metaKey || ev.ctrlKey)) { ev.preventDefault(); $('askSend').click(); }
});
$('askText').addEventListener('input', () => {
  const t = $('askText');
  growField(!!t.value.trim() || document.activeElement === t);
  $('askSend').disabled = askInFlight || !t.value.trim(); t.style.height = 'auto'; t.style.height = Math.min(t.scrollHeight, 160) + 'px';
  if (!t.value.trim()) askRebuild(null);
});
// Slice 8 step 8 (#23): the field is one line while it's empty and unfocused. Focus, typing or a prepared request grow it to
// the whole composer (the About chip, the "To:" line, ⌘↩ and the rebuild mark); empty and blurred, it shrinks back.
function growField(open) {
  const c = $('compose'), t = $('askText');
  if (c.classList.contains('open') === open) return;
  c.classList.toggle('open', open);
  if (!open) t.style.height = '';
}
function syncField() { growField(!!$('askText').value.trim() || $('compose').contains(document.activeElement)); }
$('compose').addEventListener('focusin', () => growField(true));
$('compose').addEventListener('focusout', () => setTimeout(syncField, 0));  // once focus has landed: within the composer it stays grown
document.addEventListener('focusin', ev => { if (!$('compose').contains(ev.target)) syncField(); });  // and if a blur went unseen (the window was in the back)
$('up').appendChild(icon('up')); $('down').appendChild(icon('down')); $('detailsBtn').appendChild(icon('panel'));
$('detailsBtn').addEventListener('click', () => $('selMoreHead').click());  // step 11: the panel button opens and closes Details
bindFold($('selMore'), 'details', false);

redeem().then(() => { poll(); setInterval(poll, 500); });
// A11: the same page opened again with a new ticket changes only the fragment, so the page doesn't load again: redeem it here.
window.addEventListener('hashchange', () => { redeem().then(poll); });
