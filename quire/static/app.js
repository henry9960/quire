import { api, coverOf, dialog, face, fail, field, h, icon, loadPrefs, plain, plural, prefs, savePrefs, size, toast } from './ui.js';
import { keys as readerKeys, openReader, readerOpen } from './reader.js';
import { app, first, gather, learn, on, options, tell, view as ideaView } from './ideas.js';
import { closeOptions, optionsOpen, toggleOptions } from './options.js';
import { folderTile, newFolderTile, travel } from './folders.js';

const $ = s => document.querySelector(s);
const content = $('#content');
const S = {
  view: 'library', at: null, atIndex: 0, opening: null, text: '', filters: [], sort: 'added', desc: true, layout: 'grid', cover: 136, books: [], total: 0,
  picked: new Set(), anchor: null, facets: null, devices: [], detail: null, load: 0,
  device: null, files: [], filesPicked: new Set(), jobs: new Map(),
  links: [], email: null, filled: 0, hunt: { text: '', results: null, problems: [], busy: false }, after: new Map(), waiting: null, quotes: null, synced: null,
};
await loadPrefs();
try {
  learn(await api('/api/options'));
  for (const m of options.modules) document.head.append(h('link', { rel: 'stylesheet', href: `/static/ideas/${m}.css` }));
  const loaded = await Promise.allSettled(options.modules.map(m => import(`./ideas/${m}.js`)));
  for (const r of loaded) if (r.status === 'rejected') console.error(r.reason);
  tell();
} catch (e) { console.error(e); }
for (const k of ['sort', 'desc', 'layout', 'cover']) if (typeof prefs.view[k] === typeof S[k]) S[k] = prefs.view[k];
const unfolded = new Set(prefs.view.unfolded || ['tags']); // categories open in the sidebar, 'tags' for the tags in none, 'folders' when the big folders are put away
const remember = () => { prefs.view = { sort: S.sort, desc: S.desc, layout: S.layout, cover: S.cover, unfolded: [...unfolded].slice(-60) }; savePrefs(); };
const quoted = v => `"${v.replaceAll('"', '""')}"`;
// One series is read in its own order, whatever the chosen sort.
const inSeries = () => S.filters.length === 1 && S.filters[0].field === 'series' && !S.text;
const query = () => [S.text, ...S.filters.map(f => f.field === 'raw' ? f.value : f.field === 'rating' ? `rating:${f.value}` : `${f.field}:${quoted(f.value)}`)].join(' ').trim();
const STATUS = { '': 'Not started', reading: 'Reading', read: 'Finished', paused: 'Not for now' };
// "Not for now" can be chosen while its switch is on, and stays on a book that already has it.
const statuses = now => Object.entries(STATUS).filter(([v]) => v !== 'paused' || now === 'paused' || on('paused'));

// -- loading ----------------------------------------------------------------------
async function reload({ keep = false } = {}) { // resolves when the page is drawn
  const mine = ++S.load, top = content.scrollTop;
  const page = (offset, limit) => api(`/api/books?${new URLSearchParams({ q: query(), sort: inSeries() ? 'series' : S.sort, desc: !inSeries() && S.desc ? 1 : 0, offset, limit })}`);
  const want = keep ? Math.max(100, S.books.length) : 100;
  const [data, facets] = await Promise.all([page(0, Math.min(500, want)), api('/api/facets')]);
  // Fetch as far as the person had scrolled, so that an edit doesn't lose their place.
  while (mine === S.load && data.books.length < Math.min(want, data.total)) {
    const { books } = await page(data.books.length, 500);
    if (!books.length) break;
    data.books.push(...books);
  }
  if (mine !== S.load) return;
  S.books = data.books; S.total = data.total; S.facets = facets;
  drawSections();
  if (S.view === 'library') { drawLibrary(); content.scrollTop = keep ? top : 0; if (keep) refocus(); }
  if (S.detail) openDetail(S.detail).catch(() => closeDetail());
}
// After a switch in Design options was turned.
function refresh() {
  const own = ideaView(S.view), usual = ['library', 'highlights', 'find', 'device'].includes(S.view);
  if (!own && !usual) return go('library');
  if (S.view === 'library') return reload({ keep: true }).catch(fail);
  reload({ keep: true }).then(() => own ? ideaDraw(own) : S.view === 'highlights' ? drawHighlights() : S.view === 'find' ? drawFind() : loadDevice()).catch(fail);
}
const ideaDraw = v => Promise.resolve(v.draw(content)).catch(fail);

// Redrawing replaces the cards, so the keyboard's place is found again: the same book, or the one now in its place.
function refocus() {
  if (document.activeElement !== document.body || readerOpen() || document.querySelector('dialog[open]') || S.view !== 'library' || S.at === null) return;
  const all = content.querySelectorAll('[data-id]');
  (content.querySelector(`[data-id="${S.at}"]`) || all[Math.min(S.atIndex, all.length - 1)])?.focus({ preventScroll: true });
}
function rove() {
  const all = [...content.querySelectorAll('[data-id]')], here = all.find(x => +x.dataset.id === S.at) || all[0];
  for (const x of all) x.tabIndex = x === here ? 0 : -1;
}
content.addEventListener('focusin', e => {
  const el = e.target.closest('[data-id]');
  if (!el) return;
  S.at = +el.dataset.id; S.atIndex = [...content.querySelectorAll('[data-id]')].indexOf(el);
  rove();
});

let more = false;
async function loadMore() {
  if (more || S.view !== 'library' || S.books.length >= S.total || content.querySelector('[data-whole]')) return;
  more = true;
  const mine = S.load;
  try {
    const p = new URLSearchParams({ q: query(), sort: S.sort, desc: S.desc ? 1 : 0, offset: S.books.length, limit: 100 });
    const data = await api(`/api/books?${p}`);
    if (mine !== S.load) return;
    const seen = new Set(S.books.map(b => b.id)), fresh = data.books.filter(b => !seen.has(b.id));
    S.books.push(...fresh);
    if (!fresh.length) S.total = S.books.length;
    if (S.special) return drawLibrary();
    const holder = content.querySelector('.grid, tbody');
    holder?.append(...fresh.map(S.layout === 'grid' ? card : row));
  } catch (e) { fail(e); } finally { more = false; }
}
content.addEventListener('scroll', () => { if (content.scrollTop + content.clientHeight > content.scrollHeight - 900) loadMore(); }, { passive: true });

// -- sections --------------------------------------------------------------------------
let typing;
const openGroups = new Set(['Authors']);
const has = (k, v) => S.view === 'library' && S.filters.some(x => x.field === k && x.value === v);
const item = (label, n, current, go, pic) => h('button', { class: 'nav', 'aria-current': current ? 'true' : null, onclick: () => { $('#side').classList.remove('open'); clearTimeout(typing); S.text = ''; $('#search input').value = ''; go(); } }, typeof pic === 'string' ? icon(pic) : pic, h('span', {}, label), n !== undefined && h('span', { class: 'n' }, n.toLocaleString()));
// A list hanging from the row above it. With many rows there is a box to find one.
function tree(rows, label, make) {
  const list = h('div', { class: 'tree' });
  const fill = text => { const found = rows.filter(r => r.name.toLowerCase().includes(text.toLowerCase())); list.replaceChildren(...found.slice(0, 300).map(make),
    found.length > 300 ? h('p', { class: 'hint more' }, `${(found.length - 300).toLocaleString()} more. Type above to find them.`) : ''); };
  fill('');
  return [rows.length > 15 && h('input', { placeholder: `Find in ${label.toLowerCase()}`, 'aria-label': `Find in ${label.toLowerCase()}`, oninput: e => fill(e.target.value) }), list];
}
function drawSections() {
  const f = S.facets;
  if (!f) return;
  const group = (label, key, rows) => rows.length ? h('details', { open: openGroups.has(label), ontoggle: e => openGroups[e.target.open ? 'add' : 'delete'](label) }, h('summary', {}, label),
    tree(rows, label, r => item(key === 'format' ? r.name.toUpperCase() : r.name, r.count, has(key, r.name), () => filter(key, r.name), key === 'author' && face(r.name)))) : null;
  // What the switches add: lists of books go with the others, pages of their own under Tools.
  const extra = gather('nav'), tools = extra.filter(x => !x.lists), own = x => item(x.label, x.n, x.current ?? S.view === x.view, x.go || (() => go(x.view)), x.icon);
  const scroll = $('#sections').scrollTop;
  $('#sections').replaceChildren(...[
    item('All books', f.total, S.view === 'library' && !S.filters.length, () => home(), 'books'),
    item('Reading', f.status.reading || 0, has('status', 'reading'), () => filter('status', 'reading'), 'open'),
    ...extra.filter(x => x.lists).map(own),
    item('Highlights', f.clippings, S.view === 'highlights', () => go('highlights'), 'mark'),
    item('Find free books', undefined, S.view === 'find', () => go('find'), 'search'),
    h('button', { class: 'nav soon', disabled: true, title: 'Write your own stories with Quire. Coming soon.' }, icon('spark'), h('span', {}, 'Generate'), h('span', { class: 'pill' }, 'Soon')),
    tools.length > 0 && h('div', { class: 'group' }, h('div', { class: 'label' }, 'Tools'), tools.map(own)),
    h('div', { class: 'group' }, h('div', { class: 'label' }, 'Categories', h('button', { class: 'icon', 'aria-label': 'New category', title: 'New category', onclick: () => categoryDialog() }, icon('plus'))),
      f.categories.filter(c => c.parent === null).map(branch), looseTags()),
    h('div', { class: 'group' }, h('div', { class: 'label' }, 'Links', h('button', { class: 'link', onclick: linksDialog }, S.links.length ? 'Edit' : 'Add')),
      S.links.map(l => h('a', { class: 'nav', href: l.url, target: '_blank', rel: 'noopener noreferrer', title: l.url }, icon('link'), h('span', {}, l.name)))),
    group('Authors', 'author', f.authors), group('Series', 'series', f.series), group('Formats', 'format', f.formats),
  ].filter(Boolean));
  $('#sections').scrollTop = scroll;
  drawWhere(); drawFilters();
}
// A row that unfolds. The arrow only shows or hides what is inside; the name opens it on the page.
function unfolding(key, row, kids, label) {
  const inner = h('div', { class: 'inner', inert: !unfolded.has(key) }, kids), twist = h('button', { class: 'twist', 'aria-label': `Show what is in ${label}`, 'aria-expanded': String(unfolded.has(key)) }, icon('chevron'));
  const box = h('div', { class: 'branch' }, h('div', { class: 'stem' }, twist, row), h('div', { class: 'fold' }, inner));
  twist.addEventListener('click', () => { const open = !unfolded.has(key); unfolded[open ? 'add' : 'delete'](key); twist.setAttribute('aria-expanded', String(open)); inner.inert = !open; remember(); });
  return box;
}
const tagsIn = id => S.facets.tags.filter(t => t.category === id);
const tagRow = t => {
  const el = item(t.name, t.count, has('tag', t.name), () => filter('tag', t.name));
  el.draggable = true;
  el.addEventListener('dragstart', e => { e.dataTransfer.setData('application/x-quire-tag', t.name); e.dataTransfer.effectAllowed = 'move'; });
  return el;
};
function branch(c) {
  const row = item(c.name, c.count, has('category', String(c.id)), () => enter(c), 'files'), below = S.facets.categories.filter(x => x.parent === c.id), tags = tagsIn(c.id);
  row.classList.add('cat', c.colour);
  takesTags(takesBooks(row, () => shelve(c, [...S.picked])), c.id);
  if (!below.length && !tags.length) return h('div', { class: 'branch' }, h('div', { class: 'stem' }, row));
  return unfolding(c.id, row, [below.length > 0 && h('div', { class: 'tree' }, below.map(branch)), tags.length > 0 && tree(tags, `the tags of ${c.name}`, tagRow)], c.name);
}
function looseTags() {
  const tags = tagsIn(null);
  if (!tags.length) return null;
  const row = h('button', { class: 'nav loose', onclick: e => e.currentTarget.previousSibling.click() }, icon('tag'), h('span', {}, S.facets.categories.length ? 'Other tags' : 'Tags'), h('span', { class: 'n' }, tags.length.toLocaleString()));
  return unfolding('tags', takesTags(row, null), tree(tags, 'tags', tagRow), 'the tags');
}
// Lets a tag be dragged from the sidebar into a category, or back among the others.
function takesTags(el, to) {
  const ours = e => e.dataTransfer.types.includes('application/x-quire-tag');
  el.addEventListener('dragover', e => { if (ours(e)) { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; el.classList.add('over'); } });
  el.addEventListener('dragleave', () => el.classList.remove('over'));
  el.addEventListener('drop', e => { el.classList.remove('over'); if (ours(e)) { e.preventDefault(); placeTags([e.dataTransfer.getData('application/x-quire-tag')], to); } });
  return el;
}
async function placeTags(tags, to) {
  try { await api('/api/tags/category', { method: 'PUT', json: { tags, category: to } }); if (to !== null) { unfolded.add(to); remember(); } await reload({ keep: true }); } catch (e) { fail(e); }
}

// Into a category and back out, with its books flying between the folder and the page.
const enter = c => travel(c.id, c.books.map(b => b.id), () => filter('category', String(c.id))).catch(fail);
function home() {
  const from = S.view === 'library' && S.filters.length === 1 && S.filters[0].field === 'category' && category(S.filters[0].value), back = () => { S.filters = []; return go('library'); };
  return from ? travel(from.id, from.books.map(b => b.id), back).catch(fail) : back();
}
function pathTo(c) { const up = c.parent !== null && category(c.parent); return up ? [...pathTo(up), up] : []; }

function drawWhere() {
  const d = S.devices.find(x => x.id === S.device), one = S.filters.length === 1 && S.filters[0], c = S.view === 'library' && one?.field === 'category' && category(one.value);
  const name = ideaView(S.view) ? ideaView(S.view).title : S.view === 'highlights' ? 'Highlights' : S.view === 'find' ? 'Find free books' : S.view === 'device' ? d?.name || 'Device' : one ? chipName(one) : 'All books';
  const step = (text, run) => [h('button', { class: 'crumb', onclick: run }, text), icon('chevron')];
  $('#where').replaceChildren(...[c && [step('All books', home), pathTo(c).map(x => step(x.name, () => enter(x)))].flat(3), h('span', {}, name), S.view === 'library' && S.facets && h('small', {}, S.total.toLocaleString())].flat().filter(Boolean));
}

// -- filters ------------------------------------------------------------------------------------
const FILTERS = ['status', 'format', 'rating'];
function drawFilters() {
  const f = S.facets, chosen = S.filters.filter(x => FILTERS.includes(x.field)), badge = $('#filter .n');
  badge.hidden = !chosen.length; badge.textContent = chosen.length;
  const set = (field, value) => { const was = has(field, value); S.filters = S.filters.filter(x => x.field !== field); if (!was) S.filters.push({ field, value }); S.picked.clear(); closeDetail(); drawChips(); reload().catch(fail); };
  const row = (label, field, all) => all.length > 0 && h('fieldset', {}, h('legend', {}, label), h('div', { class: 'row-of' }, all.map(([v, t, n]) => h('button', { type: 'button', class: 'choice', 'aria-pressed': String(has(field, v)), onclick: () => set(field, v) }, t, n !== undefined && h('span', { class: 'n' }, n.toLocaleString())))));
  const focus = $('#filters').contains(document.activeElement) ? [...$('#filters').querySelectorAll('button')].indexOf(document.activeElement) : -1;
  $('#filters').replaceChildren(...[
    row('Reading', 'status', statuses().map(([v, t]) => [v || 'unread', t, f.status[v] || 0])),
    row('Format', 'format', f.formats.map(x => [x.name, x.name.toUpperCase(), x.count])),
    row('Rating', 'rating', [['>=3', '3 and up'], ['>=4', '4 and up'], ['5', '5 stars']]),
    chosen.length > 0 && h('footer', {}, h('button', { type: 'button', class: 'link', onclick: () => { S.filters = S.filters.filter(x => !chosen.includes(x)); drawChips(); reload().catch(fail); } }, 'Clear filters')),
  ].filter(Boolean));
  if (focus >= 0) $('#filters').querySelectorAll('button')[focus]?.focus();
}

function linksDialog() {
  const rows = h('div', { class: 'ways' });
  const add = (l = {}) => rows.append(h('div', { class: 'linkrow' }, h('input', { value: l.name || '', placeholder: 'Name', 'aria-label': 'Name' }), h('input', { value: l.url || '', placeholder: 'https://', 'aria-label': 'Address' }),
    h('button', { type: 'button', class: 'icon', 'aria-label': 'Remove link', onclick: e => e.currentTarget.parentElement.remove() }, icon('close'))));
  S.links.forEach(add);
  if (!S.links.length) add();
  dialog('Links', [h('p', { class: 'hint' }, 'Shortcuts in the sidebar. They open in your web browser.'), rows, h('div', {}, h('button', { type: 'button', onclick: () => { add(); rows.lastChild.firstChild.focus(); } }, 'Add another'))], {
    save: 'Save links', onsave: async () => {
      const links = [...rows.children].map(r => ({ name: r.children[0].value, url: r.children[1].value.trim() })).filter(l => l.url || l.name.trim());
      const bare = links.find(l => !l.url);
      if (bare) throw new Error(`\u201c${bare.name.trim()}\u201d needs an address.`);
      ({ links: S.links } = await api('/api/links', { method: 'PUT', json: { links } }));
      drawSections();
    },
  });
}

// -- categories ---------------------------------------------------------------------------
const category = id => S.facets?.categories.find(c => c.id === +id);
const COLOURS = ['blue', 'purple', 'pink', 'red', 'orange', 'yellow', 'green', 'grey'];
// Lets books be dragged from the library onto something.
function takesBooks(el, drop) {
  const ours = e => e.dataTransfer.types.includes('application/x-quire');
  el.addEventListener('dragover', e => { if (ours(e)) { e.preventDefault(); e.stopPropagation(); e.dataTransfer.dropEffect = 'copy'; el.classList.add('over'); } });
  el.addEventListener('dragleave', () => el.classList.remove('over'));
  el.addEventListener('drop', e => { el.classList.remove('over'); if (ours(e)) { e.preventDefault(); e.stopPropagation(); drop(); } });
  return el;
}
async function shelve(c, ids, into = true) {
  const put = on => api(`/api/categories/${c.id}/books`, { method: 'POST', json: { ids, into: on } }).then(() => reload({ keep: true }));
  try { await put(into); toast(`${plural(ids.length, 'book')} ${into ? 'added to' : 'taken out of'} ${c.name}`, { action: 'Undo', run: () => put(!into).catch(fail) }); } catch (e) { fail(e); }
}
function categoryDialog(c, then) {
  const name = h('input', { value: c?.name || '', maxlength: 80 }), all = S.facets.categories, at = all.indexOf(c);
  // A category can't go inside itself or anything below it.
  let end = at + 1;
  while (c && all[end]?.depth > c.depth) end++;
  const inside = c ? new Set(all.slice(at, end)) : new Set(), here = !c && S.view === 'library' && S.filters[0]?.field === 'category' ? +S.filters[0].value : null;
  const parent = h('select', {}, h('option', { value: '' }, 'Nothing'), all.filter(x => !inside.has(x)).map(x => h('option', { value: x.id, selected: x.id === (c ? c.parent : here) }, `${'\u2003'.repeat(x.depth)}${x.name}`)));
  const now = c?.colour || COLOURS[all.length % COLOURS.length];
  const swatches = h('div', { class: 'swatches', role: 'radiogroup', 'aria-label': 'Colour' }, COLOURS.map(k => h('label', { class: k, title: k }, h('input', { type: 'radio', name: 'colour', value: k, checked: k === now, 'aria-label': k }), h('i'))));
  const tags = S.facets.tags.map(t => ({ ...t, box: h('input', { type: 'checkbox', checked: !!c && t.category === c.id }) }));
  const tagPicker = tags.length > 0 && h('div', { class: 'field' }, h('span', {}, 'Tags inside'), tags.length > 15 && h('input', { placeholder: 'Find a tag', 'aria-label': 'Find a tag', oninput: e => { for (const t of tags) t.box.parentElement.hidden = !t.name.toLowerCase().includes(e.target.value.toLowerCase()); } }),
    h('div', { class: 'tagpick' }, tags.map(t => h('label', { title: t.category && t.category !== c?.id ? `Now in ${category(t.category)?.name}` : null }, t.box, h('span', {}, t.name, h('i', {}, t.count))))), h('small', { class: 'hint' }, 'Books with these tags show up in this category by themselves.'));
  const el = dialog(c ? 'Edit category' : 'New category', [field('Name', name), h('div', { class: 'field' }, h('span', {}, 'Colour'), swatches), all.length > inside.size && field('Inside', parent), tagPicker], {
    save: c ? 'Save category' : 'Create category',
    left: c && h('button', { type: 'button', class: 'danger', onclick: () => dialog(`Delete \u201c${c.name}\u201d?`, h('p', {}, 'Its books stay in your library. The categories and tags inside it move up a level.'), { save: 'Delete category', onsave: async () => { await api(`/api/categories/${c.id}`, { method: 'DELETE' }); el.close(); S.filters = []; go('library'); } }) }, 'Delete category'),
    onsave: async () => {
      const { id } = await api(`/api/categories${c ? `/${c.id}` : ''}`, { method: c ? 'PUT' : 'POST', json: { name: name.value, colour: swatches.querySelector(':checked').value, parent: +parent.value || null } });
      const put = tags.filter(t => t.box.checked && t.category !== id).map(t => t.name), out = tags.filter(t => !t.box.checked && t.category === id).map(t => t.name);
      if (put.length) await api('/api/tags/category', { method: 'PUT', json: { tags: put, category: id } });
      if (out.length) await api('/api/tags/category', { method: 'PUT', json: { tags: out, category: null } });
      if (put.length) { unfolded.add(id); remember(); }
      if (then) await then(id);
      await reload({ keep: true }); drawChips();
    },
  });
}
// Which categories some books are in. For one book the ticks show where it is now.
function categoriesDialog(ids, now, tags = []) {
  const all = S.facets.categories;
  if (!all.length) return categoryDialog(null, id => api(`/api/categories/${id}/books`, { method: 'POST', json: { ids } }));
  const boxes = all.map(c => h('input', { type: 'checkbox', checked: !!now?.includes(c.id) }));
  const el = dialog(now ? 'Categories' : `Add ${plural(ids.length, 'book')} to categories`, h('div', { class: 'pick' }, all.map((c, i) => h('label', { class: `folder ${c.colour}`, style: { '--depth': c.depth } }, boxes[i], icon('files'), c.name, tagsIn(c.id).some(t => tags.includes(t.name)) && h('small', { class: 'hint' }, `Here through ${tagsIn(c.id).filter(t => tags.includes(t.name)).map(t => t.name).join(', ')}`)))), {
    save: now ? 'Save categories' : 'Add to categories', left: h('button', { type: 'button', onclick: () => { el.close(); categoryDialog(null, id => api(`/api/categories/${id}/books`, { method: 'POST', json: { ids } })); } }, 'New category'),
    onsave: async () => {
      for (const [i, c] of all.entries()) if (boxes[i].checked !== !!now?.includes(c.id)) await api(`/api/categories/${c.id}/books`, { method: 'POST', json: { ids, into: boxes[i].checked } });
      await reload({ keep: true });
    },
  });
}

function filter(fieldName, value) {
  S.filters = [{ field: fieldName, value }];
  return go('library');
}

function go(view, device = null) {
  S.view = view; S.device = device; S.quotes = null; S.picked.clear(); S.filesPicked.clear();
  closeDetail(); drawActions(); drawSections(); drawDocks(); drawChips();
  for (const s of ['#search', '#filter', '#sort', '#layout', '#zoom']) $(s).hidden = view !== 'library' && !(s === '#search' && on('sidesearch'));
  drawWhere();
  if (view === 'library') return reload().catch(fail);
  if (view === 'highlights') drawHighlights().catch(fail);
  if (view === 'find') { drawFind(); content.querySelector('.find input').focus(); }
  if (view === 'device') loadDevice().catch(fail);
  if (ideaView(view)) { content.replaceChildren(); ideaDraw(ideaView(view)); }
}

const chipName = f => f.field === 'category' ? category(f.value)?.name || 'Category' : f.field === 'status' ? { ...STATUS, unread: STATUS[''] }[f.value] : f.field === 'format' ? f.value.toUpperCase() : f.field === 'rating' ? { '>=3': '3 stars and up', '>=4': '4 stars and up', 5: '5 stars' }[f.value] : f.value;
function drawChips() {
  const label = chipName;
  // A category on its own is named at the top of the page.
  $('#chips').replaceChildren(...(S.view !== 'library' || (S.filters.length === 1 && S.filters[0].field === 'category') ? [] : S.filters.map(f => h('button', { 'aria-label': `Remove filter ${label(f)}`, onclick: () => { S.filters = S.filters.filter(x => x !== f); drawChips(); reload().catch(fail); } }, label(f), icon('close')))));
}

// -- library --------------------------------------------------------------------------------
// The folders above the books: every category in All books, and those inside the one that is open.
const tileOf = (c, more) => {
  const tile = folderTile(c, { tags: tagsIn(c.id), inside: S.facets.categories.filter(x => x.parent === c.id).length, open: () => enter(c), more });
  return takesTags(takesBooks(tile, () => shelve(c, [...S.picked])), c.id);
};
function folders(short) { // short when something else draws the books and what is around them
  const c = S.filters.length === 1 && S.filters[0].field === 'category' && category(S.filters[0].value);
  if (S.text || (S.filters.length && !c) || !S.facets.total) return [];
  const mine = S.facets.categories.filter(x => x.parent === (c ? c.id : null)), tags = c ? tagsIn(c.id) : [], away = !c && unfolded.has('folders');
  const add = h('button', { onclick: () => categoryDialog() }, icon('plus'), 'New category');
  const books = h('header', { class: 'band' }, h('h2', {}, 'Books'));
  if (short && !c) return [];
  if (c) return [h('header', { class: 'band' }, h('h2', { class: c.colour }, icon('files'), c.name), h('div', { class: 'row-of' }, h('button', { onclick: () => categoryDialog(c) }, icon('pencil'), 'Edit'), add)),
    tags.length > 0 && h('div', { class: 'tags' }, tags.map(t => h('button', { onclick: () => filter('tag', t.name) }, icon('tag'), t.name))), !short && mine.length > 0 && [h('div', { class: 'tiles' }, mine.map(x => tileOf(x))), books]];
  const show = h('button', { class: 'twist', 'aria-expanded': String(!away), 'aria-label': 'Show the category folders', onclick: () => { unfolded[away ? 'delete' : 'add']('folders'); remember(); drawLibrary(); } }, icon('chevron'));
  return [h('header', { class: 'band' }, h('h2', {}, show, 'Categories'), mine.length > 0 && add), !away && h('div', { class: 'tiles' }, mine.length ? mine.map(x => tileOf(x)) : newFolderTile(() => categoryDialog())), books];
}
function drawLibrary() {
  const inside = S.filters.length === 1 && S.filters[0].field === 'category' && !S.text;
  if (!S.books.length) {
    drawActions();
    const none = !S.facets.total;
    if (inside && !none) return content.replaceChildren(...folders().flat().filter(Boolean), h('div', { class: 'empty' }, h('h2', {}, 'Nothing in here yet'), h('p', {}, 'Drag books or tags onto this category in the sidebar, or press Edit and tick the tags it should hold.')));
    content.replaceChildren(h('div', { class: 'empty' },
      h('h2', {}, none ? 'Your library is empty' : 'No books match'),
      h('p', {}, none ? 'Add EPUB, Kindle, PDF, comic, Word, FB2 or text files. Drag them onto this window, or choose them. Quire copies them, so your originals stay where they are.'
        : 'Try fewer words, or clear the search to see everything.'),
      h('div', { class: 'row-of' }, none ? [h('button', { class: 'primary', onclick: quickSend }, 'Upload and send'), h('button', { onclick: addDialog }, 'Add books')]
        : h('button', { onclick: () => { S.text = ''; S.filters = []; $('#search input').value = ''; drawChips(); reload().catch(fail); } }, 'Clear search'))));
    return;
  }
  const banner = S.filters.length || S.text ? [] : gather('banner'), special = S.layout === 'grid' && first('library', S.books);
  S.special = !!special;
  banner.push(...folders(!!special).flat().filter(Boolean));
  if (special) content.replaceChildren(...banner, special);
  else if (S.layout === 'grid') content.replaceChildren(...banner, h('div', { class: 'grid', role: 'listbox', 'aria-label': 'Books', 'aria-multiselectable': 'true' }, S.books.map(card)));
  else content.replaceChildren(...banner, h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, h('input', { type: 'checkbox', 'aria-label': 'Select all', onchange: e => e.target.checked ? pickAll() : clearPick() })),
    h('th', {}, 'Title'), h('th', { class: 'hide-s' }, 'Author'), h('th', { class: 'hide-s' }, 'Series'), on('ledger') && h('th', { class: 'hide-s num' }, 'Added'), h('th', { class: 'num wide' }, 'Formats'))), h('tbody', {}, S.books.map(row))));
  rove();
  marks();
}

const seriesOf = b => b.series && `${b.series}${b.series_index != null ? ` ${b.series_index}` : ''}`;
function common(b) {
  return {
    'data-id': b.id, tabindex: -1, draggable: 'true',
    onclick: e => click(e, b), ondblclick: () => { clearTimeout(opener); S.opening = null; read(b.id); },
    onkeydown: e => { if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); if (e.key === ' ') toggle(b.id); else { choose(b.id); openDetail(b.id).then(() => $('#detail .main-actions button')?.focus()).catch(fail); } } },
    ondragend: () => { if (S.lone) clearPick(); S.lone = false; },
    ondragstart: e => { S.lone = !S.picked.has(b.id); if (S.lone) { closeDetail(); choose(b.id); } e.dataTransfer.setData('application/x-quire', '1'); e.dataTransfer.effectAllowed = 'copy'; },
  };
}
function card(b) {
  return h('article', { class: 'card', role: 'option', 'aria-label': [b.title, b.authors.join(', ') || 'unknown author', b.status && STATUS[b.status]].filter(Boolean).join(', '), ...common(b) },
    h('div', { class: 'art' }, h('div', { class: 'frame' }, coverOf(b), b.formats.length && b.formats.every(f => f.drm) ? h('span', { class: 'badge lock' }, 'Locked') : b.status && h('span', { class: `badge ${b.status}` }, b.status === 'reading' && b.place?.percent >= 1 ? `${STATUS.reading} ${whole(b.place.percent)}` : STATUS[b.status]), gather('card', b))),
    h('h3', { title: b.title }, b.title), h('p', {}, b.authors.join(', ') || 'Unknown author'));
}
function row(b) {
  return h('tr', { class: 'row', ...common(b) },
    h('td', {}, h('input', { type: 'checkbox', tabindex: -1, 'aria-label': `Select ${b.title}`, onclick: e => { e.stopPropagation(); toggle(b.id); } })),
    h('td', { class: 't', title: b.title }, on('ledger') && icon('reader'), b.title), h('td', { class: 'hide-s' }, face(b.authors[0]), b.authors.join(', ')), h('td', { class: 'hide-s' }, seriesOf(b)), on('ledger') && h('td', { class: 'hide-s num' }, new Date(b.added).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })), h('td', { class: 'num wide' }, b.formats.map(f => f.format.toUpperCase()).join(' ')));
}

function click(e, b) {
  if (e.ctrlKey || e.metaKey) return toggle(b.id);
  if (e.shiftKey && S.anchor) {
    const ids = S.books.map(x => x.id), a = ids.indexOf(S.anchor), z = ids.indexOf(b.id);
    if (a >= 0) { for (const i of ids.slice(Math.min(a, z), Math.max(a, z) + 1)) S.picked.add(i); closeDetail(); return marks(); }
  }
  // The panel would cover a book at the right, so there it waits to see whether this is a double click.
  clearTimeout(opener);
  if (!S.detail) S.opening = b.id;
  choose(b.id);
  const open = () => openDetail(b.id).catch(e => { S.opening = null; fail(e); });
  if (S.detail || e.clientX < innerWidth - 338) return open();
  opener = setTimeout(open, 260);
}
let opener;
function choose(id) { S.anchor = id; S.picked = new Set([id]); marks(); }
function toggle(id) { S.picked[S.picked.has(id) ? 'delete' : 'add'](id); S.anchor = id; if (S.picked.size !== 1) closeDetail(); marks(); }
async function pickAll() { try { S.picked = new Set((await api(`/api/ids?q=${encodeURIComponent(query())}`)).ids); closeDetail(); marks(); } catch (e) { fail(e); } }
function clearPick() { S.picked.clear(); closeDetail(); marks(); }

function marks() {
  for (const el of content.querySelectorAll('[data-id]')) {
    const on = S.picked.has(+el.dataset.id);
    el.classList.toggle('on', on);
    if (el.matches('.card')) {
      el.setAttribute('aria-selected', on);
      const tick = el.querySelector('.tick');
      if (on && S.picked.size > 1 && !tick) el.querySelector('.frame').append(h('span', { class: 'tick' }, icon('check')));
      if ((!on || S.picked.size < 2) && tick) tick.remove();
    } else el.querySelector('input').checked = on;
  }
  const every = content.querySelector('thead input');
  if (every) every.checked = S.total > 0 && S.picked.size >= S.total;
  drawActions();
}

function drawActions() {
  const bar = $('#actions'), ids = [...S.picked];
  if (S.view === 'device') {
    const files = S.files.filter(f => S.filesPicked.has(f.id));
    bar.hidden = !files.length;
    return bar.replaceChildren(h('b', {}, `${plural(files.length, 'book')} selected`),
      h('button', { class: 'primary', onclick: () => job(`/api/devices/${S.device}/fetch`, { files }) }, 'Copy to library'),
      h('button', { class: 'danger', onclick: () => removeFromDevice(files) }, 'Remove from device'));
  }
  bar.hidden = S.view !== 'library' || !ids.length || (ids.length === 1 && [S.detail, S.opening].includes(ids[0]));
  if (bar.hidden) return;
  bar.replaceChildren(h('b', {}, `${plural(ids.length, 'book')} selected`), ...sendButtons(ids),
    h('button', { onclick: () => bulkEdit(ids) }, 'Edit details'), h('button', { onclick: () => exportDialog(ids) }, 'Save copies'),
    h('button', { onclick: () => categoriesDialog(ids) }, 'Categories'), h('button', { onclick: () => convertDialog(ids) }, 'Convert'), ...gather('bulk', ids), h('button', { class: 'danger', onclick: () => remove(ids) }, 'Delete'), h('button', { class: 'plain', onclick: clearPick }, 'Clear'));
}

function sendButtons(ids) {
  const out = S.devices.filter(d => !d.problem).map((d, i) => h('button', { class: i ? '' : 'primary', onclick: () => job(`/api/devices/${d.id}/send`, { ids }) }, `Send to ${d.name}`));
  return [...out, h('button', { class: out.length ? '' : 'primary', onclick: () => sendWireless(ids) }, out.length ? 'Send another way' : 'Send to Kindle')];
}

async function sendWireless(ids) {
  let s;
  try { s = await api('/api/settings'); } catch (e) { return fail(e); }
  if (S.waiting) { ids = [...new Set([...S.waiting.ids, ...ids])]; S.waiting.el.close(); }
  const ready = s.mail && s.has_password, it = ids.length === 1 ? 'it' : 'them', plugged = S.devices.some(d => d.profile === 'kindle' && !d.problem);
  const way = (title, text, action) => h('div', { class: 'way' }, h('div', {}, h('b', {}, title), h('p', { class: 'hint' }, text)), action);
  const act = (label, run, first) => h('button', { type: 'button', class: first ? 'primary' : '', onclick: () => { el.close(); run(); } }, label);
  const el = dialog(ids.length === 1 ? 'Send to Kindle' : `Send ${ids.length} books to Kindle`, h('div', { class: 'ways' },
    !plugged && way('Cable', `Plug in your Kindle and unlock it. Quire sends ${it} as soon as the Kindle appears.`, h('span', { class: 'badge' }, 'Waiting')),
    ready ? way('Email', `To ${s.mail.kindle}, from ${s.mail.sender}.`, act('Email now', () => job('/api/email', { ids }), true))
      : way('Email', 'Connect your email account once. After that, sending takes one step with no cable.', act('Set up email', () => settingsDialog(ids), plugged)),
    way('Amazon\u2019s page', 'Opens in your browser next to a folder with the files ready to drag in. Up to 200 MB.', act('Open page', () => job('/api/amazon', { ids })))), { cancel: 'Close' });
  if (!plugged) { S.waiting = { ids, el }; el.addEventListener('close', () => { S.waiting = null; }); }
}

// -- details ------------------------------------------------------------------------------------
let detailLoad = 0;
async function openDetail(id) {
  const mine = ++detailLoad, b = await api(`/api/books/${id}`), box = $('#detail');
  if (mine !== detailLoad) return;
  const again = S.detail === id, spots = () => [...box.querySelectorAll('button, select')], spot = again ? spots().indexOf(document.activeElement) : -1, top = again ? box.scrollTop : 0;
  S.detail = id; S.opening = null;
  const locked = b.formats.length && b.formats.every(f => f.drm);
  const link = (text, k, v) => h('button', { class: 'link', onclick: () => filter(k, v ?? text) }, text);
  const about = plain(b.description), more = gather('detailActions', b);
  box.hidden = false;
  box.replaceChildren(...[
    h('div', { class: 'top' }, 'Details', h('button', { class: 'icon', 'aria-label': 'Close details', onclick: () => clearPick() }, icon('close'))),
    h('div', { class: 'front' }, coverOf(b, true)), h('h2', {}, b.title),
    h('p', { class: 'by' }, face(b.authors[0]), b.authors.length ? b.authors.flatMap((a, i) => [i ? ', ' : '', link(a, 'author')]) : 'Unknown author'),
    b.series && h('p', {}, link(seriesOf(b), 'series', b.series)),
    h('div', { class: 'stars', role: 'group', 'aria-label': 'Rating' }, [1, 2, 3, 4, 5].map(n => h('button', { 'aria-label': plural(n, 'star'), 'aria-pressed': String(b.rating >= n), onclick: () => patch(id, { rating: b.rating === n ? 0 : n }) }, icon('star')))),
    h('div', { class: 'main-actions' }, locked ? h('p', { class: 'hint' }, 'This book is locked with DRM. It opens only in the app or on the device it was bought for.')
      : h('button', { onclick: () => read(id) }, !(b.place?.percent > 0) ? 'Read' : b.place.percent >= (b.place.kindle ? 98 : 100) ? 'Read again' : `Continue ${b.place.kindle ? 'from your Kindle' : 'reading'} (${whole(b.place.percent)})`), ...sendButtons([id]),
    h('div', { class: 'row-of' }, h('button', { onclick: () => editDialog(b) }, 'Edit details'), h('button', { onclick: () => exportDialog([id]) }, 'Save a copy'), h('button', { class: 'danger', onclick: () => remove([id]) }, 'Delete')), more.length > 0 && h('details', { class: 'extras', open: S.extras, ontoggle: e => { S.extras = e.target.open; } }, h('summary', {}, 'More'), more)),
    h('label', { class: 'field' }, h('span', {}, 'Reading status'), h('select', { onchange: e => patch(id, { status: e.target.value }) }, statuses(b.status).map(([v, t]) => h('option', { value: v, selected: v === b.status }, t)))),
    b.kindle && h('p', { class: 'hint' }, onKindle(b.kindle)),
    ...gather('detail', b),
    h('div', { class: 'tags' }, b.categories.map(category).filter(Boolean).map(c => h('button', { class: `folder ${c.colour}`, onclick: () => filter('category', String(c.id)) }, icon('files'), c.name)),
      h('button', { onclick: () => categoriesDialog([id], b.categories, b.tags) }, b.categories.length ? 'Change' : 'Add to a category')),
    about && h('p', { class: 'about' }, about),
    b.tags.length ? h('div', { class: 'tags' }, b.tags.map(t => h('button', { onclick: () => filter('tag', t) }, t))) : null,
    h('dl', {}, ...[['Published', [b.publisher, b.pubdate].filter(Boolean).join(', ')], ['Language', b.language], ...Object.entries(b.identifiers).map(([k, v]) => k === 'url' && /^https?:/.test(v) ? ['Web page', h('a', { href: v, target: '_blank', rel: 'noopener noreferrer' }, v.replace(/^https?:\/\/(www\.)?/, ''))] : [k.toUpperCase(), v]), ['Added', new Date(b.added).toLocaleDateString()]]
      .filter(x => x[1]).flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])),
    h('div', {}, b.formats.map(f => h('div', { class: 'file' }, h('b', {}, f.format.toUpperCase()), h('span', {}, size(f.size) + (f.drm ? ', locked' : '')),
      b.formats.length > 1 && h('button', { class: 'icon', 'aria-label': `Remove ${f.format.toUpperCase()} file`, onclick: () => dialog(`Remove the ${f.format.toUpperCase()} file?`, h('p', {}, 'The book and its other files stay. The removed file goes to Quire\u2019s trash.'), { save: 'Remove file', onsave: async () => { const { tokens } = await api(`/api/books/${id}/files/${f.format}`, { method: 'DELETE' }); await reload({ keep: true }); toast(`${f.format.toUpperCase()} file moved to trash`, { action: 'Undo', run: () => restore(tokens) }); } }) }, icon('close'))))),
    h('div', { class: 'row-of', style: { marginTop: '10px' } }, b.formats.some(f => !f.drm && !['pdf', 'kfx'].includes(f.format)) && h('button', { onclick: () => convertDialog([id]) }, 'Convert'), h('button', { onclick: () => api(`/api/books/${id}/reveal`, { method: 'POST', json: {} }).catch(fail) }, 'Show in folder')),
    b.clippings.some(c => c.text) ? h('div', { class: 'page' }, h('h3', {}, 'Highlights'), inOrder(b.clippings).map(quote)) : null,
  ].filter(Boolean));
  box.scrollTop = top;
  if (spot >= 0) spots()[spot]?.focus({ preventScroll: true });
  drawActions();
}
const whole = n => `${n > 0 && n < 1 ? 'under 1' : Math.floor(n)}%`;
function onKindle(k) {
  const day = k.read_at && new Date(k.read_at).toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' });
  return `On your Kindle: ${[k.percent != null ? `${whole(k.percent)} read` : 'opened', day && `last opened ${day}`].filter(Boolean).join(', ')}${k.furthest > k.percent + 2 ? `. Furthest page: ${whole(k.furthest)}` : ''}`;
}
function closeDetail() { detailLoad++; clearTimeout(opener); S.opening = null; S.detail = null; $('#detail').hidden = true; $('#detail').replaceChildren(); }
async function patch(id, changes) { try { await api(`/api/books/${id}`, { method: 'PATCH', json: changes }); await reload({ keep: true }); } catch (e) { fail(e); } }
const read = id => openReader(id, () => reload({ keep: true }).catch(fail)).catch(fail);
const list = v => v.split(',').map(x => x.trim()).filter(Boolean);
const names = v => v.split(/[;&]/).map(x => x.trim()).filter(Boolean);

function editDialog(b) {
  const i = {
    title: h('input', { value: b.title, required: true }), authors: h('input', { value: b.authors.join('; ') }), series: h('input', { value: b.series }),
    series_index: h('input', { value: b.series_index ?? '', inputmode: 'decimal' }), tags: h('input', { value: b.tags.join(', ') }), publisher: h('input', { value: b.publisher }),
    pubdate: h('input', { value: b.pubdate, placeholder: '2024-05-31' }), language: h('input', { value: b.language, placeholder: 'en' }), isbn: h('input', { value: b.identifiers.isbn || '' }),
    title_sort: h('input', { value: b.title_sort }), author_sort: h('input', { value: b.author_sort }), description: h('textarea', { rows: 6, value: plain(b.description) }),
  };
  const was = Object.fromEntries(Object.entries(i).map(([k, el]) => [k, el.value]));
  let coverUrl = '', coverFile = null;
  const coverNote = h('span', { class: 'hint' }, b.cover ? 'Using the current cover' : 'No cover yet');
  const file = h('input', { type: 'file', accept: 'image/*', hidden: true, onchange: () => { coverFile = file.files[0]; coverUrl = ''; if (coverFile) coverNote.textContent = `Will use ${coverFile.name}`; } });
  dialog('Edit details', [
    h('div', { class: 'row-of' }, h('button', { type: 'button', onclick: () => lookup(i, url => { coverUrl = url; coverFile = null; coverNote.textContent = 'Will use the cover found online'; }) }, 'Look up online'),
      h('button', { type: 'button', onclick: () => file.click() }, 'Choose cover'), file, coverNote),
    field('Title', i.title), field('Authors', i.authors, 'Separate several authors with a semicolon.'),
    h('div', { class: 'pair w' }, field('Series', i.series), field('Number in series', i.series_index)),
    field('Tags', i.tags, 'Separate tags with commas.'), h('div', { class: 'pair' }, field('Publisher', i.publisher), field('Published', i.pubdate)),
    h('div', { class: 'pair' }, field('Language', i.language), field('ISBN', i.isbn)), field('Description', i.description),
    h('details', {}, h('summary', {}, 'Sorting'), h('div', { class: 'pair' }, field('Sort title as', i.title_sort), field('Sort author as', i.author_sort))),
  ], {
    save: 'Save details', onsave: async () => {
      const c = {};
      for (const [k, el] of Object.entries(i)) if (el.value !== was[k]) c[k] = k === 'tags' ? list(el.value) : k === 'authors' ? names(el.value) : el.value;
      if ('isbn' in c) { const ids = { ...b.identifiers, isbn: c.isbn }; delete c.isbn; c.identifiers = ids; }
      if (Object.keys(c).length) await api(`/api/books/${b.id}`, { method: 'PATCH', json: c });
      Object.assign(was, Object.fromEntries(Object.entries(i).map(([k, el]) => [k, el.value])));
      if (coverFile) { const form = new FormData(); form.append('file', coverFile); await api(`/api/books/${b.id}/cover`, { method: 'POST', form }); }
      else if (coverUrl) await api(`/api/books/${b.id}/cover`, { method: 'POST', json: { url: coverUrl } });
      await reload({ keep: true });
      gather('saved', b.id, b);
    },
  });
}

async function lookup(i, useCover) {
  const holder = h('div', {}, h('p', { class: 'hint' }, 'Searching Open Library and Google Books'));
  const el = dialog('Look up online', [h('p', { class: 'hint' }, 'Only the title, author and ISBN are sent.'), holder], { cancel: 'Close', wide: true });
  try {
    const q = new URLSearchParams({ title: i.title.value, author: names(i.authors.value)[0] || '', isbn: i.isbn.value });
    const { results } = await api(`/api/lookup?${q}`);
    holder.replaceChildren(...(results.length ? results.map(r => h('div', { class: 'result' }, r.cover_url ? h('img', { src: r.cover_url, alt: '', referrerpolicy: 'no-referrer' }) : h('span', { class: 'none' }),
      h('div', {}, h('b', {}, r.title), h('div', {}, r.authors.join(', ')), h('small', { class: 'hint' }, [r.publisher, r.pubdate, r.source].filter(Boolean).join(', '))),
      h('button', { type: 'button', onclick: () => {
        i.title.value = r.title; if (r.authors.length) i.authors.value = r.authors.join('; ');
        for (const k of ['publisher', 'pubdate', 'isbn', 'language']) if (r[k]) i[k].value = r[k];
        if (r.description) i.description.value = plain(r.description);
        if (r.tags.length && !i.tags.value) i.tags.value = r.tags.map(t => t.replaceAll(',', '')).join(', ');
        if (r.cover_url) useCover(r.cover_url);
        el.close();
      } }, 'Use this'))) : [h('p', {}, 'Nothing found. Check the spelling, or try the ISBN.')]));
  } catch (e) { holder.replaceChildren(h('p', { class: 'error' }, e.message)); }
}

function bulkEdit(ids) {
  const add = h('input'), gone = h('input'), author = h('input'), series = h('input'), status = h('select', {}, h('option', { value: '-' }, 'Leave as it is'), statuses().map(([v, t]) => h('option', { value: v }, t)));
  dialog(`Edit ${plural(ids.length, 'book')}`, [h('p', { class: 'hint' }, 'Fields you leave empty stay as they are.'), field('Add tags', add, 'Separate tags with commas.'), field('Remove tags', gone), field('Set author', author), field('Set series', series), field('Reading status', status)], {
    save: 'Save details', onsave: async () => {
      const c = {};
      if (add.value.trim()) c.add_tags = list(add.value);
      if (gone.value.trim()) c.remove_tags = list(gone.value);
      if (author.value.trim()) c.authors = names(author.value);
      if (series.value.trim()) c.series = series.value;
      if (status.value !== '-') c.status = status.value;
      const r = Object.keys(c).length ? await api('/api/books/bulk', { method: 'POST', json: { ids, changes: c } }) : { errors: [] };
      if (r.errors.length) toast(`${plural(r.errors.length, 'book')} couldn\u2019t be changed`, { list: r.errors });
      await reload({ keep: true });
    },
  });
}

function remove(ids) {
  if (ids.length <= 20) return trash(ids);
  dialog(`Delete ${ids.length.toLocaleString()} books?`, h('p', {}, 'They go to Quire\u2019s trash, and you can restore them from Settings.'), { save: 'Delete books', onsave: () => trash(ids) });
}
async function trash(ids) {
  try {
    const only = ids.length === 1 && S.books.find(b => b.id === ids[0]);
    const { tokens, errors } = await api('/api/books/delete', { method: 'POST', json: { ids } });
    S.picked.clear(); closeDetail();
    await reload({ keep: true });
    if (tokens.length) toast(`${only ? `\u201c${only.title}\u201d` : plural(tokens.length, 'book')} moved to trash`, { action: 'Undo', run: () => restore(tokens) });
    if (errors.length) toast(`${plural(errors.length, 'book')} couldn\u2019t be deleted`, { list: errors });
  } catch (e) { fail(e); }
}

async function restore(tokens) {
  try {
    const { ids, errors } = await api('/api/trash/restore', { method: 'POST', json: { tokens } });
    await reload({ keep: true });
    if (ids.length) toast(`${plural(ids.length, 'item')} restored`);
    if (errors.length) toast(`${plural(errors.length, 'item')} couldn\u2019t be restored`, { list: errors });
    return ids.length;
  } catch (e) { fail(e); return 0; }
}
async function trashDialog() {
  let items;
  try { ({ items } = await api('/api/trash')); } catch (e) { return fail(e); }
  dialog('Trash', items.length ? h('div', { class: 'bin' }, items.map(t => {
    const line = h('div', { class: 'result' }, h('div', {}, h('b', {}, t.title), h('div', {}, t.authors.join(', ')), h('small', { class: 'hint' }, `${t.only ? `${t.only} only, deleted` : 'Deleted'} ${new Date(t.deleted).toLocaleDateString()}`)),
      h('button', { type: 'button', onclick: async e => {
        const b = e.currentTarget, all = line.parentElement; b.disabled = true;
        try {
          const { errors } = await api('/api/trash/restore', { method: 'POST', json: { tokens: [t.token] } });
          if (errors.length) throw new Error(errors[0]);
          line.remove(); if (!all.children.length) all.replaceChildren(h('p', {}, 'The trash is empty.'));
          await reload({ keep: true });
        } catch (x) { b.disabled = false; line.querySelector('.error')?.remove(); line.firstChild.append(h('div', { class: 'error' }, x.message)); }
      } }, 'Restore'));
    return line;
  })) : h('p', {}, 'The trash is empty.'), { cancel: 'Close', wide: true });
}

function convertDialog(ids) {
  const to = h('select', {}, h('option', { value: 'azw3' }, 'AZW3, for Kindle over USB'), h('option', { value: 'epub' }, 'EPUB, for most other readers and Send to Kindle'));
  dialog(ids.length === 1 ? 'Convert book' : `Convert ${ids.length} books`, [field('New format', to), h('p', { class: 'hint' }, 'The new file is added beside the original. You don\u2019t need this before sending to a device: Quire converts on the way.')], { save: 'Convert', onsave: () => start('/api/convert', { ids, to: to.value }) });
}

function folderField(label, hint) {
  const input = h('input', { placeholder: 'C:\\Books', style: { flex: '1', minWidth: '0' } });
  const pick = h('button', { type: 'button', hidden: true, onclick: async () => { try { const r = await api('/api/pick-folder', { method: 'POST', json: {} }); if (r.path) input.value = r.path; } catch (e) { fail(e); } } }, 'Browse');
  api('/api/settings').then(s => { pick.hidden = !s.can_pick; }).catch(() => {});
  return [input, h('div', { class: 'field' }, h('span', {}, label), h('div', { class: 'row-of', style: { flexWrap: 'nowrap' } }, input, pick), hint && h('small', { class: 'hint' }, hint))];
}
function exportDialog(ids) {
  const [input, el] = folderField('Folder', 'EPUB copies include any details and cover you changed.');
  input.setAttribute('aria-label', 'Folder');
  dialog(ids.length === 1 ? 'Save a copy' : 'Save copies', el, { save: 'Save here', onsave: () => start('/api/export', { ids, folder: input.value }) });
}

const BOOKS = '.epub,.azw3,.azw,.kfx,.mobi,.prc,.pdf,.cbz,.fb2,.docx,.txt,.html,.htm';
function addDialog() {
  const files = h('input', { type: 'file', multiple: true, hidden: true, accept: BOOKS, onchange: () => { if (files.files.length) { upload([...files.files]); el.close(); } } });
  const [input, folder] = folderField('Or add a whole folder', 'If it\u2019s a calibre library, its details, tags and covers come too. Nothing in it is changed.');
  input.setAttribute('aria-label', 'Folder');
  const links = h('textarea', { rows: 3, placeholder: 'https://', 'aria-label': 'Links', spellcheck: 'false' });
  const el = dialog('Add books', [h('div', {}, h('button', { type: 'button', class: 'primary', onclick: () => files.click() }, 'Choose files'), files),
    h('div', { class: 'field' }, h('span', {}, 'Or paste links to essays and articles'), links, h('small', { class: 'hint' }, 'One on each line. Quire fills in the title, author, date and pictures. You can also press Ctrl+V anywhere in the library.'),
      h('div', { class: 'row-of' }, h('button', { type: 'button', onclick: async () => { if (await addLinks(links.value)) el.close(); } }, 'Add links'))), folder],
    { save: 'Add folder', quiet: true, onsave: () => start('/api/import/path', { path: input.value }) });
}

// Web pages become books, in the category on show or else in Essays.
async function addLinks(text) {
  const only = S.view === 'library' && S.filters.length === 1 && S.filters[0].field === 'category' ? Number(S.filters[0].value) : null;
  try { await start('/api/import/links', { text, category: only }); return true; } catch (e) { fail(e); return false; }
}
const allLinks = text => /^\s*https?:\/\/\S+(\s+https?:\/\/\S+)*\s*$/i.test(text);
addEventListener('paste', e => {
  const text = e.clipboardData?.getData('text/plain') || '', field = e.target.closest?.('input, textarea, [contenteditable]');
  if (!allLinks(text) || readerOpen() || document.querySelector('dialog[open]') || (field && field !== $('#search input'))) return;
  e.preventDefault();
  addLinks(text);
});

// Where "Upload and send" goes: a plugged-in Kindle first, then the Kindle's email address, then any other device.
function destination() {
  const ready = S.devices.filter(d => !d.problem), kindle = ready.filter(d => d.profile === 'kindle');
  return kindle.find(d => d.connection !== 'folder') || kindle[0] || (S.email && { id: 'email', name: S.email }) || ready[0] || null;
}
function quickSend() {
  const files = h('input', { type: 'file', multiple: true, hidden: true, accept: BOOKS, onchange: () => { if (files.files.length) uploadAndSend([...files.files]); files.remove(); } });
  document.body.append(files);
  files.click();
}
const uploadAndSend = files => upload(files, destination()?.id || 'ask');
// Books that were added while nothing was connected. A Kindle may have been plugged in since.
function deliver(ids) {
  const to = destination();
  if (!ids.length) return;
  if (to) job(to.id === 'email' ? '/api/email' : `/api/devices/${to.id}/send`, { ids }); else sendWireless(ids);
}

async function upload(files, to) {
  const note = toast(`Copying ${plural(files.length, 'file')}`, { sticky: true });
  try {
    // Batches keep any single request to a sensible size.
    let batch = [], weight = 0, left = 0, all = false;
    const got = [], done = () => { if (all && !left) deliver([...new Set(got)]); };
    const flush = async () => { if (!batch.length) return; const form = new FormData(); batch.forEach(f => form.append('files', f, f.name)); batch = []; weight = 0; if (to && to !== 'ask') form.append('send', to); const { job: j } = await api('/api/import', { method: 'POST', form }); if (to === 'ask') { left++; S.after.set(j.id, ids => { got.push(...ids); left--; done(); }); } track(j); };
    if (files.some(f => f.size > 1e9)) throw new Error('One of those files is over 1 GB. Put it in a folder and use Add books, then Add folder.');
    for (const f of files) { if (weight + f.size > 5e8 || batch.length >= 100) await flush(); batch.push(f); weight += f.size; }
    await flush();
    all = true; done();
  } catch (e) { fail(e); all = true; } finally { note.remove(); }
}

// -- jobs -----------------------------------------------------------------------------------------------
async function start(path, json) { track((await api(path, { method: 'POST', json })).job); }
const job = (path, json) => start(path, json).catch(fail);
let polling = false;
function track(j) {
  if (!S.jobs.has(j.id)) {
    const el = h('div', { class: 'toast' }, h('div', { class: 'row-of' }, h('span', { class: 'what' }), h('button', { onclick: () => api(`/api/jobs/${j.id}/cancel`, { method: 'POST', json: {} }).catch(fail) }, 'Cancel')), h('progress', { max: 100 }), h('small'));
    $('#toasts').append(el);
    S.jobs.set(j.id, el);
  }
  const el = S.jobs.get(j.id);
  el.querySelector('.what').textContent = j.total > 1 ? `${j.label}, ${Math.min(j.done + 1, j.total)} of ${j.total}` : j.label;
  el.querySelector('progress').value = j.percent;
  el.querySelector('small').textContent = j.state === 'waiting' ? 'Waiting for earlier work' : j.current;
  if (!polling) poll();
}
async function poll() {
  polling = true;
  let misses = 0;
  while (S.jobs.size) {
    await new Promise(r => setTimeout(r, 400));
    try {
      const { jobs } = await api(`/api/jobs?ids=${[...S.jobs.keys()]}`), byId = new Map(jobs.map(j => [j.id, j]));
      misses = 0;
      for (const [id, el] of [...S.jobs]) {
        const j = byId.get(id);
        if (j && ['waiting', 'running'].includes(j.state)) { track(j); continue; }
        el.remove(); S.jobs.delete(id);
        if (j) finished(j);
      }
    } catch (e) {
      if (++misses < 5) continue;
      for (const el of S.jobs.values()) el.remove();
      S.jobs.clear(); fail(e);
    }
  }
  polling = false;
}
function finished(j) {
  const bad = j.results.filter(r => !r.ok).map(r => `${r.title}: ${r.message}`), notes = j.results.filter(r => r.ok && r.message && r.result !== 'same').map(r => `${r.title}: ${r.message}`);
  const n = k => j.results.filter(r => r.result === k).length, done = { send: 'sent', email: 'emailed', convert: 'converted', export: 'saved', remove: 'removed', amazon: 'ready', listen: 'read aloud' }[j.kind];
  let text = j.state === 'failed' ? j.error : '';
  if (!text && ['import', 'fetch', 'get'].includes(j.kind)) text = [n('added') && `${plural(n('added'), 'book')} added`, n('format') && `${plural(n('format'), 'format')} added to existing books`, n('duplicate') && `${n('duplicate')} already in your library`].filter(Boolean).join(', ');
  else if (!text && j.ok) text = [j.ok > n('same') && `${plural(j.ok - n('same'), 'book')} ${done}`, n('same') && `${plural(n('same'), 'book')} already had that format`].filter(Boolean).join(', ');
  if (j.kind === 'amazon' && j.ok) text += '. Drag the files from the folder that opened onto Amazon\u2019s page';
  if (j.state === 'cancelled') text = text ? `Stopped. ${text}` : 'Stopped';
  if (bad.length) text = `${text ? text + '. ' : ''}${plural(bad.length, 'book')} couldn\u2019t be ${{ import: 'added', fetch: 'copied', get: 'downloaded' }[j.kind] || done}`;
  if (j.kind === 'addsend') {
    const sent = j.results.filter(r => r.ok), where = j.label.replace('Adding and sending to ', '');
    text = [j.state === 'failed' && j.error, j.state === 'cancelled' && 'Stopped', sent.length && `${sent.length === 1 ? sent[0].title : plural(sent.length, 'book')} sent to ${where}${where.includes('@') ? '. It shows up when the Kindle next syncs over Wi-Fi' : ''}`,
      bad.length && `${plural(bad.length, 'book')} couldn\u2019t be sent`].filter(Boolean).join('. ');
  }
  if (['send', 'email'].includes(j.kind) && j.ok) {
    const sent = j.results.filter(r => r.ok), where = j.label.replace(/^(Sending|Emailing) to /, '');
    text = [j.state === 'cancelled' && 'Stopped', `${sent.length === 1 ? sent[0].title : plural(sent.length, 'book')} ${j.kind === 'email' ? 'emailed' : 'sent'} to ${where}${j.kind === 'email' ? '. It shows up when the Kindle next syncs over Wi-Fi' : ''}`,
      bad.length && `${plural(bad.length, 'book')} couldn\u2019t be sent`].filter(Boolean).join('. ');
  }
  if (j.kind === 'links') {
    const got = j.results.filter(r => r.ok), fresh = got.filter(r => r.result === 'added'), here = got.filter(r => r.result === 'duplicate').length, more = got.length - fresh.length - here, places = [...new Set(fresh.map(r => r.where))];
    text = [j.state === 'failed' && j.error, j.state === 'cancelled' && 'Stopped', fresh.length && `${fresh.length === 1 ? fresh[0].title : plural(fresh.length, 'page')} added${places.length === 1 ? ` to ${places[0]}` : ''}`,
      here && (here === 1 && got.length === 1 ? `You already have ${got[0].title}` : `${here} already in your library`), more && `${plural(more, 'file')} added to ${more === 1 ? 'a book' : 'books'} you already have`, bad.length && `${plural(bad.length, 'link')} couldn\u2019t be added`].filter(Boolean).join('. ');
    toast(text || 'Done', { list: [...bad, ...notes], sticky: j.state === 'failed', ...(fresh.length && { action: `Send to ${destination()?.name || 'Kindle'}`, run: () => deliver(fresh.map(r => r.book)) }) });
    return void reload({ keep: true }).catch(fail);
  }
  if (j.kind === 'sync') { if (j.state === 'done') { S.synced = j.id; synced(j.results[0], true); } else toast(j.error || 'Stopped', { sticky: j.state === 'failed' }); return; }
  if (j.kind !== 'listen' || j.state !== 'done' || bad.length) toast(text || 'Done', { list: [...bad, ...notes], sticky: j.state === 'failed' });
  const after = S.after.get(j.id);
  if (after) { S.after.delete(j.id); after([...new Set(j.results.filter(r => r.ok && r.book).map(r => r.book))]); }
  if (['import', 'fetch', 'convert', 'addsend', 'get'].includes(j.kind)) reload({ keep: true }).catch(fail);
  if (S.view === 'device' && ['send', 'addsend', 'remove', 'fetch'].includes(j.kind)) { S.filesPicked.clear(); loadDevice().catch(fail); }
}

// What came over from the Kindle: new highlights and the place in each book.
function synced(r, asked) {
  const found = [r.highlights && plural(r.highlights, 'new highlight or note', 'new highlights and notes'), r.books && `your place in ${plural(r.books, 'book')}`].filter(Boolean).join(' and ');
  gather('synced', r);
  if (r.said?.length) toast(found ? `Saved from your Kindle: ${found}` : 'Your Kindle is up to date', { list: r.said });
  else if (found) toast(`Saved from your Kindle: ${found}`); else if (asked) toast('Your Kindle is up to date. Nothing new to save.');
  if (!found && !r.said?.length) return;
  reload({ keep: true }).catch(fail);
  if (S.view === 'highlights') drawHighlights().catch(fail);
}

// -- devices ------------------------------------------------------------------------------------------------
function drawDocks() {
  const box = $('#docks');
  if (!S.devices.length) {
    return box.replaceChildren(h('div', { class: 'nodock' }, 'Plug in a Kindle or Kobo and unlock it. It appears here.', h('button', { class: 'link', onclick: folderDialog }, 'Use a folder or memory card')));
  }
  box.replaceChildren(...S.devices.map(d => {
    const el = h('button', { class: `dock${d.problem ? ' problem' : ''}`, 'data-device': d.problem ? null : d.id, 'aria-current': S.view === 'device' && S.device === d.id ? 'true' : null, onclick: () => { $('#side').classList.remove('open'); go('device', d.id); },
      ondragover: e => { if (e.dataTransfer.types.includes('application/x-quire')) { e.preventDefault(); e.stopPropagation(); e.dataTransfer.dropEffect = 'copy'; el.classList.add('over'); } }, ondragleave: () => el.classList.remove('over'),
      ondrop: e => { el.classList.remove('over'); if (!e.dataTransfer.types.includes('application/x-quire')) return; e.preventDefault(); e.stopPropagation(); job(`/api/devices/${d.id}/send`, { ids: [...S.picked] }); } },
    h('b', {}, d.name), d.problem ? h('small', {}, d.problem) : [d.free != null && [h('meter', { min: 0, max: d.total || 1, value: d.total - d.free, 'aria-label': 'Space used' }), h('small', {}, `${size(d.free)} free of ${size(d.total)}`)], h('small', {}, 'Drop books here to send them')]);
    return el;
  }));
}
let devicesWere = '';
async function pollDevices() {
  try {
    if (!document.hidden) {
      const { devices, warning, email, synced: last, filled } = await api('/api/devices'), now = JSON.stringify(devices);
      S.email = email;
      if (filled !== S.filled) { S.filled = filled; reload({ keep: true }).catch(() => {}); }
      if (last && last.id !== S.synced) { const seen = S.synced; S.synced = last.id; if (seen !== null || last.ago < 60) synced(last); }
      S.synced ??= 0;
      const to = destination();
      $('#quick').title = to ? `Choose files. They go into your library and to ${to.name}.` : 'Choose files. They go into your library, then you pick how to send them.';
      if (now !== devicesWere) {
        const ids = d => d.map(x => x.id).join();
        const changed = ids(devices) !== ids(S.devices);
        devicesWere = now; S.devices = devices;
        if (!$('.dock.over')) drawDocks();
        const kindle = S.waiting && devices.find(d => d.profile === 'kindle' && !d.problem);
        if (kindle) { const { ids, el } = S.waiting; el.close(); job(`/api/devices/${kindle.id}/send`, { ids }); }
        if (changed) { drawActions(); if (S.detail) openDetail(S.detail).catch(() => {}); }
        if (S.view === 'device' && !devices.some(d => d.id === S.device)) { toast('The device was disconnected'); go('library'); }
      }
      if (warning && !pollDevices.told) { pollDevices.told = true; toast(warning, { sticky: true }); }
    }
  } catch { /* the next real action reports it */ }
  setTimeout(pollDevices, 2500);
}

async function loadDevice() {
  const id = S.device, d = S.devices.find(x => x.id === id);
  if (!d) return;
  if (!content.querySelector('.device-page')) content.replaceChildren(h('div', { class: 'empty' }, h('p', {}, `Reading ${d.name}`)));
  const { books } = await api(`/api/devices/${id}/books`);
  if (S.device !== id || S.view !== 'device') return;
  S.files = books;
  const kept = new Set(books.map(f => f.id));
  S.filesPicked = new Set([...S.filesPicked].filter(x => kept.has(x)));
  const boxes = [], set = (f, on) => { S.filesPicked[on ? 'add' : 'delete'](f.id); };
  const sync = () => { boxes.forEach(([f, c, r]) => { c.checked = S.filesPicked.has(f.id); r.classList.toggle('on', c.checked); }); drawActions(); };
  const onlyHere = books.filter(f => !f.small && (!f.book || !f.sure));
  content.replaceChildren(h('div', { class: 'page device-page' },
    h('header', {}, h('div', {}, h('h2', {}, d.name), h('p', { class: 'hint' }, `${plural(books.length, 'book')}, ${onlyHere.length} not in your library`)),
      h('div', { class: 'row-of' },
        onlyHere.length ? h('button', { class: 'primary', onclick: () => { S.filesPicked = new Set(onlyHere.map(f => f.id)); sync(); } }, 'Select books not in library') : null,
        d.profile === 'kindle' && h('button', { title: 'Saves highlights, notes and your place in each book. This also happens whenever you plug the Kindle in.', onclick: () => job(`/api/devices/${id}/sync`, {}) }, 'Sync now'),
        d.can_eject && h('button', { onclick: async () => { try { await api(`/api/devices/${id}/eject`, { method: 'POST', json: {} }); toast('Windows is ejecting the device. Wait for it to disappear before unplugging.'); } catch (e) { fail(e); } } }, 'Eject'),
        d.connection === 'folder' && h('button', { onclick: async () => { try { S.devices = (await api(`/api/folders/${id}`, { method: 'DELETE' })).devices; go('library'); } catch (e) { fail(e); } } }, 'Stop using this folder'))), gather('device', d),
    books.length ? h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, h('input', { type: 'checkbox', 'aria-label': 'Select all', onchange: e => { S.filesPicked = new Set(e.target.checked ? books.map(f => f.id) : []); sync(); } })), h('th', {}, 'Title'), h('th', { class: 'hide-s' }, 'In library'), h('th', { class: 'num' }, 'Format'), h('th', { class: 'num' }, 'Size'))),
      h('tbody', {}, books.map(f => {
        const c = h('input', { type: 'checkbox', 'aria-label': `Select ${f.title}`, onclick: e => { e.stopPropagation(); set(f, c.checked); sync(); } });
        const r = h('tr', { class: 'row', onclick: () => { set(f, !S.filesPicked.has(f.id)); sync(); } }, h('td', {}, c), h('td', { class: 't', title: f.path }, f.title), h('td', { class: 'hide-s' }, f.small ? 'Made by Quire' : !f.book ? 'Only on this device' : f.sure ? 'Yes' : 'Perhaps, by title'), h('td', { class: 'num' }, f.format.toUpperCase()), h('td', { class: 'num' }, size(f.size)));
        boxes.push([f, c, r]);
        return r;
      }))) : h('div', { class: 'empty' }, h('h2', {}, 'No books here yet'), h('p', {}, `Drag books from your library onto ${d.name} at the left.`))));
  sync();
}
function removeFromDevice(files) {
  const only = files.filter(f => !f.small && (!f.book || !f.sure)).length, one = only === 1;
  dialog(`Remove ${plural(files.length, 'book')} from this device?`, [h('p', {}, 'The files are deleted from the device. This can\u2019t be undone.'),
    only > 0 && h('p', { class: 'error' }, `Quire can\u2019t tell that ${plural(only, 'book')} of these ${one ? 'is' : 'are'} in your library. Copy ${one ? 'it' : 'them'} first if you want to keep ${one ? 'it' : 'them'}.`)],
  { save: 'Remove from device', onsave: () => start(`/api/devices/${S.device}/remove`, { files }) });
}
function folderDialog() {
  const [input, el] = folderField('Folder', 'A memory card, a synced folder, or any reader that shows up as a drive.');
  input.setAttribute('aria-label', 'Folder');
  dialog('Use a folder as a device', el, { save: 'Use this folder', onsave: async () => { S.devices = (await api('/api/folders', { method: 'POST', json: { path: input.value } })).devices; drawDocks(); drawActions(); } });
}

// -- finding books ------------------------------------------------------------------------------------------
function drawFind() {
  const { hunt } = S, input = h('input', { type: 'search', value: hunt.text, placeholder: 'Title or author', 'aria-label': 'Title or author', autocomplete: 'off', spellcheck: 'false' });
  const get = async (f, then) => { try { const { job: j } = await api('/api/get', { method: 'POST', json: { key: f.key } }); if (then) S.after.set(j.id, then); track(j); } catch (e) { fail(e); } };
  const found = f => h('div', { class: 'found' }, h('div', {}, h('b', {}, f.title), h('p', {}, f.authors.join(', ') || 'Unknown author'),
    h('small', { class: 'hint' }, [f.source_name, f.format.toUpperCase(), f.language, f.rights].filter(Boolean).join(', '), f.page && /^https?:/.test(f.page) && [' ', h('a', { class: 'about-link', href: f.page, target: '_blank', rel: 'noopener noreferrer' }, 'About this book')])),
  h('div', { class: 'row-of' }, h('button', { onclick: () => get(f) }, 'Get'), h('button', { class: 'primary', onclick: () => get(f, deliver) }, 'Get and send')));
  content.replaceChildren(h('div', { class: 'page' },
    h('header', {}, h('div', {}, h('h2', {}, 'Find free books'), h('p', { class: 'hint' }, 'Searches Project Gutenberg, Standard Ebooks and any catalogue you add.')), h('button', { onclick: sourcesDialog }, 'Catalogues')), gather('findIntro'),
    h('form', { class: 'find', onsubmit: e => { e.preventDefault(); search(input.value); } }, input, h('button', { class: 'primary', disabled: hunt.busy }, 'Search')),
    hunt.busy ? h('p', { class: 'hint' }, 'Searching. The first search takes a little longer, because Gutenberg\u2019s catalogue is downloaded once a month.')
      : hunt.results && [hunt.problems.map(p => h('p', { class: 'error' }, `${p.source}: ${p.message}`)), hunt.results.length ? hunt.results.map(found) : h('p', {}, 'Nothing found. Newer books are usually still in copyright, so they aren\u2019t free here.'), gather('find', hunt.text)]));
}
async function search(text) {
  if (!text.trim() || S.hunt.busy) return;
  S.hunt = { text, results: null, problems: [], busy: true };
  drawFind();
  try { const got = await api(`/api/find?q=${encodeURIComponent(text)}`); Object.assign(S.hunt, got); } catch (e) { fail(e); }
  S.hunt.busy = false;
  if (S.view === 'find') drawFind();
}
async function sourcesDialog() {
  let sources;
  try { ({ sources } = await api('/api/sources')); } catch (e) { return fail(e); }
  const box = h('div', { class: 'ways' }), draw = () => box.replaceChildren(...sources.map(s => h('div', { class: 'way' }, h('div', {}, h('b', {}, s.name), h('p', { class: 'hint' }, s.home)),
    s.removable && h('button', { type: 'button', onclick: async () => { try { ({ sources } = await api(`/api/sources/${s.id}`, { method: 'DELETE' })); draw(); } catch (e) { fail(e); } } }, 'Remove'))));
  draw();
  const i = Object.fromEntries(['address', 'name', 'user'].map(k => [k, h('input', { autocomplete: 'off', placeholder: { address: 'https://example.org/opds', name: 'Optional', user: 'Only if it needs one' }[k] })])), password = h('input', { type: 'password', autocomplete: 'off' });
  dialog('Catalogues', [box, h('h3', {}, 'Add a catalogue'), h('p', { class: 'hint' }, 'Paste the OPDS address of a library, publisher or calibre server you may download from.'), field('Address', i.address), field('Name', i.name), h('div', { class: 'pair' }, field('Sign-in name', i.user), field('Password', password, 'Kept in Windows Credential Manager.'))],
    { save: 'Add catalogue', cancel: 'Close', onsave: async () => { await api('/api/sources', { method: 'POST', json: { address: i.address.value, name: i.name.value, user: i.user.value, password: password.value } }); toast('Catalogue added'); } });
}

// -- highlights ----------------------------------------------------------------------------------------------------
const quote = c => h('div', { class: `quote${c.kind === 'note' ? ' note' : ''}` }, c.text, h('small', {}, [c.kind === 'note' && 'Note', c.page && `Page ${c.page}`, c.location && `Location ${c.location}`].filter(Boolean).join(', ')), gather('quote', c));
const placeOf = c => parseInt(c.location || c.page, 10) || 0;
const inOrder = all => all.filter(c => c.text).sort((x, y) => placeOf(x) - placeOf(y));
async function drawHighlights() {
  const { clippings, books } = await api('/api/clippings');
  if (S.view !== 'highlights') return;
  const file = h('input', { type: 'file', accept: '.txt', hidden: true, onchange: async () => {
    if (!file.files[0]) return;
    const form = new FormData(); form.append('file', file.files[0]);
    try { const r = await api('/api/clippings/import', { method: 'POST', form }); toast(r.added ? `${plural(r.added, 'new highlight')} imported` : 'No new highlights'); S.facets = await api('/api/facets'); drawSections(); drawHighlights().catch(fail); } catch (e) { fail(e); }
  } });
  const choose = h('button', { onclick: () => file.click() }, 'Import My Clippings.txt'), known = new Map(books.map(b => [b.id, b]));
  const save = path => h('a', { class: 'button', href: path, download: 'highlights.md' }, 'Save as Markdown');
  const groups = Map.groupBy(clippings.filter(c => c.text), c => known.has(c.book) ? String(c.book) : `${c.title}\n${c.author}`);
  if (!groups.size) return content.replaceChildren(h('div', { class: 'empty' }, h('h2', {}, 'No highlights yet'), h('p', {}, 'Highlight something on your Kindle, then plug it in. Quire saves your highlights, notes and place in each book by itself. You can also import the My Clippings.txt file from the Kindle\u2019s documents folder.'), choose, file));
  // A highlight of a book that isn't in the library still gets a cover, drawn from its title.
  const bookOf = g => known.get(g[0].book) || { id: null, title: g[0].title, authors: g[0].author ? [g[0].author] : [], cover: 0 };
  const count = g => { const notes = g.filter(c => c.kind === 'note').length, marks = g.length - notes; return [marks && plural(marks, 'highlight'), notes && plural(notes, 'note')].filter(Boolean).join(', '); };
  const show = key => { S.quotes = key; draw(); content.scrollTop = 0; content.querySelector('button, .card')?.focus({ preventScroll: true }); };
  function draw() {
    const g = groups.get(S.quotes);
    if (g) {
      const b = bookOf(g);
      return content.replaceChildren(h('div', { class: 'page' }, h('button', { class: 'link back', onclick: () => show(null) }, 'All highlights'),
        h('header', { class: 'about-book' }, h('div', { class: 'frame' }, coverOf(b)), h('div', {}, h('h2', {}, b.title), h('p', { class: 'hint' }, [b.authors.join(', '), count(g)].filter(Boolean).join('. ')),
          h('div', { class: 'row-of' }, b.id && h('button', { onclick: () => read(b.id) }, 'Read'), b.id && save(`/api/clippings.md?book=${b.id}`), b.id && gather('highlights', b, g)))),
        inOrder(g).map(quote)));
    }
    S.quotes = null;
    const all = [...groups].sort((x, y) => Math.max(...y[1].map(c => c.id)) - Math.max(...x[1].map(c => c.id)));
    content.replaceChildren(h('div', { class: 'page' }, h('header', {}, h('h2', {}, 'Highlights'), h('div', { class: 'row-of' }, choose, file, save('/api/clippings.md'))),
      h('div', { class: 'grid' }, all.map(([key, g]) => { const b = bookOf(g); return h('button', { class: 'card', onclick: () => show(key) }, h('div', { class: 'art' }, h('div', { class: 'frame' }, coverOf(b))), h('h3', { title: b.title }, b.title), h('p', {}, count(g))); }))));
  }
  draw();
}

// -- settings -----------------------------------------------------------------------------------------------------------
const HOSTS = { 'gmail.com': 'smtp.gmail.com', 'googlemail.com': 'smtp.gmail.com', 'icloud.com': 'smtp.mail.me.com', 'me.com': 'smtp.mail.me.com', 'yahoo.com': 'smtp.mail.yahoo.com', 'yahoo.co.uk': 'smtp.mail.yahoo.com', 'fastmail.com': 'smtp.fastmail.com', 'aol.com': 'smtp.aol.com' };
async function settingsDialog(send) {
  let s, ready = false;
  try { s = await api('/api/settings'); } catch (e) { return fail(e); }
  const m = s.mail || {};
  const kindle = h('input', { value: m.kindle || '', placeholder: 'name_123@kindle.com', autocomplete: 'off' }), sender = h('input', { type: 'email', value: m.sender || '', placeholder: 'you@example.com', autocomplete: 'off' }), host = h('input', { value: m.host || '', placeholder: 'smtp.example.com' }),
    port = h('input', { value: m.port || 465, inputmode: 'numeric' }), user = h('input', { value: m.user && m.user !== m.sender ? m.user : '', placeholder: 'Same as your email' }), password = h('input', { type: 'password', autocomplete: 'off', placeholder: s.has_password ? 'Saved. Leave empty to keep it' : '' });
  sender.addEventListener('change', () => { const known = HOSTS[sender.value.split('@')[1]?.toLowerCase()]; if (known && !host.value) { host.value = known; port.value = known === 'smtp.mail.me.com' ? 587 : 465; } });
  const bin = h('span', {}, `${size(s.trash.size)} in ${plural(s.trash.items, 'item')}`);
  const el = dialog('Settings', [
    h('h3', {}, 'Send to Kindle by email'),
    h('p', { class: 'hint' }, 'Quire emails books from your own account. Find your Kindle\u2019s address, and approve the address you send from, on Amazon under Content and Devices, Preferences, Personal Document Settings.'),
    field('Kindle address', kindle), field('Your email', sender), h('div', { class: 'pair w' }, field('Outgoing mail server', host), field('Port', port)), field('Sign-in name', user),
    field('App password', password, 'Gmail, iCloud and Yahoo need an app password made in your account\u2019s security settings. It is kept in Windows Credential Manager. Outlook.com no longer allows this kind of sign-in.'),
    h('h3', {}, 'Library'), h('p', { class: 'hint' }, s.library),
    h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: s.lookup, onchange: async e => { const c = e.currentTarget; try { await api('/api/settings/lookup', { method: 'PUT', json: { on: c.checked } }); } catch (x) { c.checked = !c.checked; fail(x); } } }), 'Fill in missing details when books are added',
      h('span', { class: 'hint' }, 'Sends the title, author and ISBN to Open Library and Google Books. Details a book already has are never changed.')), h('div', { class: 'row-of' }, 'Trash: ', bin, s.trash.items ? h('button', { type: 'button', onclick: () => { el.close(); trashDialog(); } }, 'Show trash') : null, s.trash.items ? h('button', { type: 'button', onclick: e => { const b = e.currentTarget; dialog('Empty the trash?', h('p', {}, `${plural(s.trash.items, 'deleted item')} will be erased. This can\u2019t be undone.`), { save: 'Empty trash', onsave: async () => { const t = await api('/api/trash/empty', { method: 'POST', json: {} }); bin.textContent = `${size(t.size)} in ${plural(t.items, 'item')}`; b.remove(); } }); } }, 'Empty trash') : null),
    h('h3', {}, 'Devices'), h('div', {}, h('button', { type: 'button', onclick: () => { el.close(); folderDialog(); } }, 'Use a folder or memory card')),
    s.can_quit && h('div', {}, h('button', { type: 'button', onclick: async () => { try { await api('/api/quit', { method: 'POST', json: {} }); document.body.replaceChildren(h('div', { class: 'empty' }, h('h2', {}, 'Quire has closed'), h('p', {}, 'You can close this tab. Start Quire again whenever you like.'))); } catch (e) { fail(e); } } }, 'Quit Quire')),
    h('p', { class: 'hint' }, `Quire ${s.version}`),
  ], {
    save: 'Test and save email', cancel: 'Close', left: s.mail && h('button', { type: 'button', class: 'danger', onclick: async () => { try { await api('/api/settings/mail', { method: 'DELETE' }); el.close(); toast('Email settings removed'); } catch (e) { fail(e); } } }, 'Remove email'),
    onsave: async () => { await api('/api/settings/mail', { method: 'PUT', json: { kindle: kindle.value, sender: sender.value, host: host.value, port: port.value, user: user.value, password: password.value } }); ready = true; toast('Signed in. Send to Kindle is ready.'); },
  });
  // Opened on the way to sending something, so go on with that.
  if (send) el.addEventListener('close', () => { if (ready) job('/api/email', { ids: send }); else sendWireless(send); });
}

// -- wiring ----------------------------------------------------------------------------------------------------------------
$('#search input').addEventListener('input', e => { clearTimeout(typing); typing = setTimeout(() => { S.text = e.target.value; S.picked.clear(); if (S.view !== 'library') { S.filters = []; return go('library'); } drawActions(); reload().catch(fail); }, 180); });
$('#sort').value = `${S.sort}-${S.desc ? 1 : 0}`;
$('#sort').addEventListener('change', e => { const [a, b] = e.target.value.split('-'); S.sort = a; S.desc = b === '1'; remember(); reload().catch(fail); });
const drawLayout = () => { for (const b of $('#layout').children) b.setAttribute('aria-pressed', String(b.dataset.layout === S.layout)); };
const drawCovers = () => content.style.setProperty('--cover', `${S.cover}px`);
S.cover = Math.min(216, Math.max(104, S.cover)); $('#zoom').value = S.cover; drawCovers();
$('#zoom').addEventListener('input', e => { S.cover = +e.target.value; drawCovers(); });
$('#zoom').addEventListener('change', remember);
$('#layout').addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; S.layout = b.dataset.layout; remember(); drawLayout(); drawLibrary(); });
$('#quick').addEventListener('click', quickSend);
$('#add').addEventListener('click', addDialog);
$('#settings').addEventListener('click', () => settingsDialog());
$('#options').addEventListener('click', toggleOptions);
$('#menu').addEventListener('click', () => $('#side').classList.toggle('open'));
$('#main').addEventListener('click', e => { if (!e.target.closest('#menu')) $('#side').classList.remove('open'); });

addEventListener('keydown', e => {
  if (readerOpen()) return readerKeys(e);
  if (document.querySelector('dialog[open]')) return;
  const inField = /INPUT|TEXTAREA|SELECT/.test(e.target.tagName) && e.target.type !== 'checkbox';
  if (e.key === 'Escape' && optionsOpen()) return closeOptions();
  if (e.key.toLowerCase() === 'k' && (e.ctrlKey || e.metaKey) && !$('#search').hidden) { e.preventDefault(); $('#side').classList.toggle('open', on('sidesearch')); $('#search input').select(); return; }
  if (e.key === '/' && !inField) { e.preventDefault(); $('#search input').focus(); }
  if (e.key === 'Escape') { if (inField) e.target.blur(); else { const inPanel = e.target.closest?.('#detail'); clearPick(); if (inPanel) refocus(); } }
  if (S.view !== 'library' || inField) return;
  if (e.key === 'a' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); pickAll(); }
  if (e.key === 'Delete' && S.picked.size) remove([...S.picked]);
  const here = e.target.closest?.('[data-id]');
  if (here && /^Arrow/.test(e.key)) {
    const all = [...content.querySelectorAll('[data-id]')], i = all.indexOf(here);
    const wide = S.layout === 'grid' ? all.findIndex(x => x.offsetTop > all[0].offsetTop + 40) : 1, across = wide < 0 ? all.length : wide;
    const to = all[i + { ArrowRight: 1, ArrowLeft: -1, ArrowDown: across, ArrowUp: -across }[e.key]];
    if (to) { e.preventDefault(); to.focus(); to.scrollIntoView({ block: 'nearest' }); }
  }
});

let depth = 0;
const outside = e => e.dataTransfer?.types.includes('Files');
const zoneAt = e => e.target.closest?.('[data-zone], [data-device]');
const light = zone => { for (const el of document.querySelectorAll('#drop .over, .dock.over')) if (el !== zone) el.classList.remove('over'); zone?.classList.add('over'); };
function showDrop() {
  const to = destination();
  $('#drop').replaceChildren(h('div', { 'data-zone': 'add' }, first('drop', 'blue') || icon('plus'), h('b', {}, 'Add to library'), h('span', {}, 'Keep it in Quire')),
    h('div', { 'data-zone': 'send' }, first('drop', 'green') || icon('send'), h('b', {}, `Add and send to ${to ? to.name : 'Kindle'}`), h('span', {}, to ? 'Converted on the way if it needs to be' : 'You pick cable or email next')));
  $('#drop').hidden = false;
}
const endDrop = () => { depth = 0; document.body.classList.remove('dragging'); $('#drop').hidden = true; light(null); };
addEventListener('dragenter', e => { if (outside(e)) document.body.classList.add('dragging'); if (outside(e) && !readerOpen() && !document.querySelector('dialog[open]')) { if (!depth++) showDrop(); } });
addEventListener('dragleave', e => { if (outside(e) && --depth <= 0) endDrop(); });
addEventListener('dragover', e => { if (outside(e)) { e.preventDefault(); if (document.querySelector('dialog[open]')) e.dataTransfer.dropEffect = 'none'; light(zoneAt(e)); } });
addEventListener('drop', async e => {
  if (!outside(e)) return;
  e.preventDefault();
  const zone = zoneAt(e), shown = !$('#drop').hidden;
  endDrop();
  if (!shown) return void (readerOpen() && toast('Go back to the library first, then drop the files.'));
  const entries = [...e.dataTransfer.items].map(i => i.webkitGetAsEntry?.()).filter(Boolean), files = [];
  const walk = async x => {
    if (x.isFile) files.push(await new Promise((ok, no) => x.file(ok, no)));
    else { const reader = x.createReader(); for (;;) { const some = await new Promise((ok, no) => reader.readEntries(ok, no)); if (!some.length) break; for (const y of some) await walk(y); } }
  };
  try { for (const x of entries) await walk(x); } catch { return toast('Some of those files couldn\u2019t be read.'); }
  const books = files.filter(f => /\.(epub|azw3?|kfx|mobi|prc|pdf|cbz|fb2|docx|txt|html?)$/i.test(f.name));
  if (books.length && books.length < files.length) toast(`${plural(files.length - books.length, 'file')} skipped. Quire can\u2019t read that kind of file.`);
  if (books.length && zone?.dataset.device) upload(books, zone.dataset.device);
  else if (books.length && zone?.dataset.zone === 'send') uploadAndSend(books);
  else if (books.length) upload(books);
  else toast('None of those files are books Quire can read.');
});

Object.assign(app, { S, tileOf, content, reload, refresh, go, filter, card, category, takesBooks, shelve, categoryDialog, openDetail, closeDetail, patch, read, editDialog, sendButtons, sendWireless, destination, deliver, job, start, track, after: S.after, seriesOf, placeOf, inOrder, quote, folderField, marks, drawSections });
drawLayout(); drawDocks();
api('/api/links').then(({ links }) => { S.links = links; drawSections(); }).catch(() => {});
go('library');
pollDevices();
api('/api/jobs').then(({ jobs }) => jobs.filter(j => ['waiting', 'running'].includes(j.state)).forEach(track)).catch(() => {});
