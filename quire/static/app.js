import { api, coverOf, dialog, face, fact, fail, field, h, icon, loadPrefs, mac, menu, plain, plural, prefs, savePrefs, sideways, size, toast } from './ui.js';
import { searchRating } from './search-rating.js';
import { keys as readerKeys, openReader, readerOpen } from './reader.js';
import { app, first, gather, ideas, learn, on, partOf, view as viewOf } from './ideas.js';
import { folderRow, folderTile, newFolderTile, slate, unplugged } from './folders.js';
import { closeup } from './closeup.js';
import { explorer } from './explore.js';
import { arrive, leaving, lively, packing } from './motion.js';
import { moves } from './moves.js';
import { picker } from './picker.js';
import { BLOGS } from './lists.js';
import { readingList } from './reading.js';
import { rightClicks } from './rightclick.js';
import { symbol, SYMBOLS, symbolFor } from './symbols.js';
import { vitals } from './vitals.js';
import { mailDialog as mailing } from './mailing.js';
import { guide } from './welcome.js';
import { insideBooks } from './inside.js';
import { sortThemes } from './themes.js';
import { webReads } from './webreads.js';

const $ = s => document.querySelector(s);
const content = $('#content');
const S = {
  view: 'library', full: false, at: null, atIndex: 0, opening: null, text: '', filters: [], sort: 'added', desc: true, layout: 'grid', cover: 136, current: true, books: [], total: 0,
  picked: new Set(), anchor: null, facets: null, devices: [], detail: null, load: 0,
  device: null, files: [], filesPicked: new Set(), jobs: new Map(),
  email: null, filled: 0, hunt: { text: '', results: null, problems: [], busy: false }, after: new Map(), waiting: null, quotes: null, synced: null,
};
await loadPrefs();
try {
  learn(await api('/api/ideas'));
  for (const m of ideas.modules) document.head.append(h('link', { rel: 'stylesheet', href: `/static/ideas/${m}.css` }));
  const loaded = await Promise.allSettled(ideas.modules.map(m => import(`./ideas/${m}.js`)));
  for (const r of loaded) if (r.status === 'rejected') console.error(r.reason);
} catch (e) { console.error(e); }
for (const k of ['sort', 'desc', 'layout', 'cover', 'current']) if (typeof prefs.view[k] === typeof S[k]) S[k] = prefs.view[k];
const openGroups = new Set(prefs.view.groups || ['Categories']); // the parts of the sidebar that are open
openGroups.delete('Tags'); // put away each time Quire starts, because there are many
const unfolded = new Set(prefs.view.unfolded || []); // has 'folders' when the big folders are put away
const remember = () => { prefs.view = { ...prefs.view, sort: S.sort, desc: S.desc, layout: S.layout, cover: S.cover, current: S.current, unfolded: [...unfolded].slice(-60), groups: [...openGroups] }; savePrefs(); };
const quoted = v => `"${v.replaceAll('"', '""')}"`;
// One series is read in its own order, whatever the chosen sort.
const inSeries = () => S.filters.length === 1 && S.filters[0].field === 'series' && !S.text;
// How long a book takes, by the speed in the settings.
const LENGTHS = { short: ['Under 3 hr', 0, 3], medium: ['3 to 8 hr', 3, 8], long: ['Over 8 hr', 8, 0] };
const lasting = v => { const [, from, to] = LENGTHS[v], words = hours => Math.round(hours * 60 * (S.facets?.speed || 240)); return [from && `words:>=${words(from)}`, to && `words:<${words(to)}`].filter(Boolean).join(' '); };
const among = () => S.filters.map(f => f.field === 'raw' ? f.value : f.field === 'length' ? lasting(f.value) : f.field === 'rating' ? `rating:${f.value}` : `${f.field}:${quoted(f.value)}`).join(' ');
const query = () => `${S.text} ${among()}${without()}`.trim();
// Saved pages wait in Blogs to read, so they aren't also among the books in Want to read. The ones that were read are in Completed.
const waits = () => S.view === 'library' && !S.text && S.filters[0]?.field === 'status' && S.filters[0].value === 'want' && (S.filters.length === 1 || S.filters.length === 2 && S.filters[1].field === 'category');
const readLater = () => S.facets?.lists.find(l => l.name === BLOGS), savedPages = f => f?.field === 'list' && readLater()?.id === +f.value;
const without = () => waits() && readLater() ? ` -list:${readLater().id}` : savedPages(named()) ? ' -status:read' : '';
// The whole library starts with what is being read, whatever the chosen sort, unless that is turned off.
const everything = () => S.current && !S.text && !S.filters.length;
const STATUS = { want: 'Want to read', reading: 'Reading', read: 'Finished' };

// -- loading ----------------------------------------------------------------------
async function reload({ keep = false, panel = true } = {}) { // resolves when the page is drawn
  const mine = ++S.load, top = content.scrollTop;
  if (S.view === 'reading') {
    const [list, facets, later] = await Promise.all([api('/api/reading'), api('/api/facets'), web.later()]);
    if (mine !== S.load) return;
    S.books = list.books; S.total = list.books.length; S.facets = facets;
    drawSections(); readings.draw(content, web.apart(list, later), { ...later, setUp: web.setUp }); marks(); content.scrollTop = keep ? top : 0;
    if (S.detail && panel) openDetail(S.detail).catch(() => closeDetail());
    return;
  }
  const page = (offset, limit) => api(`/api/books?${new URLSearchParams({ q: query(), sort: inSeries() ? 'series' : S.sort, desc: !inSeries() && S.desc ? 1 : 0, reading: everything() ? 1 : 0, offset, limit })}`);
  const want = keep ? Math.max(100, S.books.length) : 100;
  const [data, facets, list, later] = await Promise.all([page(0, Math.min(500, want)), api('/api/facets'), ...waits() && S.filters.length === 1 ? [api('/api/reading'), web.later()] : []]);
  // Fetch as far as the person had scrolled, so that an edit doesn't lose their place.
  while (mine === S.load && data.books.length < Math.min(want, data.total)) {
    const { books } = await page(data.books.length, 500);
    if (!books.length) break;
    data.books.push(...books);
  }
  if (mine !== S.load) return;
  S.books = data.books; S.total = data.total; S.facets = facets; S.toRead = list && web.apart(list, later);
  drawSections();
  if (S.view === 'library') { drawLibrary(); content.scrollTop = keep ? top : 0; if (keep) refocus(); within.look(); }
  if (S.detail && panel) openDetail(S.detail).catch(() => closeDetail());
}
const ideaView = name => web.view(name) || viewOf(name);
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
  if (!el || S.view !== 'library') return;
  S.at = +el.dataset.id; S.atIndex = [...content.querySelectorAll('[data-id]')].indexOf(el);
  rove();
});

let more = false;
async function loadMore() {
  if (more || S.view !== 'library' || S.books.length >= S.total || content.querySelector('[data-whole]')) return;
  more = true;
  const mine = S.load;
  try {
    const p = new URLSearchParams({ q: query(), sort: S.sort, desc: S.desc ? 1 : 0, reading: everything() ? 1 : 0, offset: S.books.length, limit: 100 });
    const data = await api(`/api/books?${p}`);
    if (mine !== S.load) return;
    const seen = new Set(S.books.map(b => b.id)), fresh = data.books.filter(b => !seen.has(b.id));
    S.books.push(...fresh);
    if (!fresh.length) S.total = S.books.length;
    const holder = content.querySelector('.grid, tbody');
    holder?.append(...fresh.map(S.layout === 'grid' ? keptCard : row));
  } catch (e) { fail(e); } finally { more = false; }
}
content.addEventListener('scroll', () => { if (content.scrollTop + content.clientHeight > content.scrollHeight - 900) loadMore(); }, { passive: true });

// -- sections --------------------------------------------------------------------------
let typing;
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
  const part = (label, kids, more) => h('details', { open: openGroups.has(label), ontoggle: e => { if (e.target.open !== openGroups.has(label)) { openGroups[e.target.open ? 'add' : 'delete'](label); remember(); } } }, h('summary', {}, label, more), kids);
  const group = (label, key, rows) => rows.length > 0 && part(label, tree(rows, label, r => item(r.name, r.count, has(key, r.name), () => filter(key, r.name), key === 'author' && face(r.name))));
  const under = id => f.categories.filter(c => c.parent === id).flatMap(c => [folderNav(c), f.categories.some(x => x.parent === c.id) && h('div', { class: 'nest' }, under(c.id))]);
  const tags = [...f.tags].sort((a, b) => b.count - a.count || tagName(a.name).localeCompare(tagName(b.name)));
  const scroll = $('#sections').scrollTop;
  $('#sections').replaceChildren(...[
    item('All books', f.total, S.view === 'library' && !S.filters.length, () => home(), 'books'),
    item('Discover', undefined, S.view === 'find', () => go('find'), 'search'),
    item('Reading list', f.status.reading || 0, S.view === 'reading' || waits() || ['status', 'list'].includes(named()?.field), () => go('reading'), 'open'),
    item('Highlights', f.clippings, S.view === 'highlights', () => go('highlights'), 'mark'),
    ...web.nav().map(([label, name, pic]) => item(label, undefined, S.view === name, () => go(name), pic)),
    ...gather('nav').map(x => item(x.label, undefined, S.view === x.view, () => go(x.view), x.icon)),
    part('Categories', under(null), h('button', { class: 'icon', 'aria-label': 'New category', title: 'New category', onclick: e => { e.preventDefault(); categoryDialog(); } }, icon('plus'))),
    f.total > 0 && part('Tags', [tags.length > 0 && tree(tags, 'tags', tagNav), (!tags.length || tags.some(t => !f.themes.includes(t.name))) && h('button', { class: 'nav sorter', onclick: () => sortThemes(reload) }, icon('filter'), h('span', {}, 'Sort into themes'))].filter(Boolean)),
    group('Authors', 'author', f.authors), group('Series', 'series', f.series),
  ].filter(Boolean));
  $('#sections').scrollTop = scroll;
  drawWhere(); drawFilters();
}
const folderNav = c => {
  const row = item(c.name, c.count, has('category', String(c.id)), () => enter(c), 'files');
  row.classList.add('cat', c.colour); row.dataset.category = c.id;
  return takesBooks(row, () => shelve(c, [...S.picked]));
};
// Many tags come from library catalogues. They are shown in plainer words, and kept as they are.
function tagName(tag) {
  const plain = t => { const last = t.split(' / ').at(-1).trim() || t; return last === last.toUpperCase() && last.length > 4 ? last[0] + last.slice(1).toLowerCase() : last.replace(/^(.+), (\w+) aspects$/i, (_, what, side) => `${what} (${side})`); };
  const name = plain(tag);
  return S.facets?.tags.some(t => t.name !== tag && plain(t.name) === name) ? tag : name;  // two that would look the same
}
// A theme has a colour of its own.
const tint = t => { const n = S.facets?.themes.indexOf(t) ?? -1; return n < 0 ? null : { '--tint': `hsl(${(n * 137) % 360} 72% 70%)` }; };
const tagNav = t => { const row = item(tagName(t.name), t.count, has('tag', t.name), () => filter('tag', t.name), 'tag'); row.classList.add('tagged'); if (tint(t.name)) row.style.setProperty('--tint', tint(t.name)['--tint']); row.title = `${plural(t.count, 'book')} tagged \u201c${t.name}\u201d`; return row; };

const enter = c => filter('category', String(c.id));
const home = () => { S.filters = []; return go('library'); };
function pathTo(c) { const up = c.parent !== null && category(c.parent); return up ? [...pathTo(up), up] : []; }

// One filter on its own is the name of the page. More of them, or words to search for, are shown below it.
const named = () => S.view === 'library' && S.filters.length === 1 && !S.text && S.filters[0];
const TONES = { blue: '#4c9dff', purple: '#a78bfa', pink: '#ee7fb4', red: '#ef7565', orange: '#f0954a', yellow: '#e6bd45', green: '#5dbd7d', grey: '#9a9a9a' };
function drawWhere() {
  const d = S.devices.find(x => x.id === S.device), deep = waits() && S.filters[1], one = deep || named(), c = one?.field === 'category' && category(one.value);
  const name = ideaView(S.view) ? ideaView(S.view).title : S.view === 'highlights' ? 'Highlights' : S.view === 'reading' ? 'Reading list' : S.view === 'find' ? 'Discover' : S.view === 'device' ? d?.name || 'Device' : one ? one.field === 'status' && one.value === 'read' ? 'Completed' : chipName(one) : S.text ? 'Results' : 'All books';
  const step = (text, run) => [h('button', { class: 'crumb', onclick: run }, text), icon('chevron')], n = S.view === 'library' ? S.facets && S.total : S.view === 'device' && S.files.length;
  const trail = [one && (['status', 'list'].includes(one.field) ? step('Reading list', () => go('reading')) : deep ? [step('Reading list', () => go('reading')), step(STATUS.want, () => filter('status', 'want'))] : step('All books', home)), c && !deep && pathTo(c).map(x => step(x.name, () => enter(x)))].flat(3).filter(Boolean);
  $('#where').replaceChildren(...[trail.length > 0 && h('span', { class: 'trail' }, trail), h('span', { class: 'name', title: name }, name), n > 0 && h('small', {}, n.toLocaleString())].filter(Boolean));
  $('#where').style.setProperty('--tone', c ? TONES[c.colour] : one?.field === 'tag' && tint(one.value)?.['--tint'] || { reading: TONES.orange, highlights: TONES.yellow, find: TONES.purple, device: TONES.green }[S.view] || TONES.blue);
  document.body.dataset.view = S.view;
}

// -- filters ------------------------------------------------------------------------------------
const FILTERS = ['status', 'format', 'rating', 'length'];
const SORTS = [['added', true, 'Added', 'Oldest first', 'Newest first'], ['touched', true, 'Last used', 'Oldest first', 'Latest first'], ['title', false, 'Title', 'A to Z', 'Z to A'], ['author', false, 'Author', 'A to Z', 'Z to A'],
  ['series', false, 'Series', 'A to Z', 'Z to A'], ['rating', true, 'Rating', 'Lowest first', 'Highest first'], ['pubdate', true, 'Published', 'Oldest first', 'Newest first'], ['length', false, 'Length', 'Shortest first', 'Longest first']];
const STATES = { want: 'mark', reading: 'open', read: 'done' };
// The parts of the View menu.
const controls = {
  opts: (n, kind, all) => h('div', { class: `opts ${kind}`, style: { '--n': n } }, all.map(([text, yes, run, pic, count]) => h('button', { type: 'button', class: count === 0 && 'nothing', 'aria-pressed': String(yes), onclick: run }, pic && icon(pic), text, count !== undefined && h('span', { class: 'n' }, count.toLocaleString())))),
  group: (label, side, ...kids) => h('div', { role: 'group', 'aria-label': label }, h('header', {}, label, side), kids),
  flip: (label, yes, run) => h('label', {}, label, h('input', { type: 'checkbox', role: 'switch', checked: yes, onchange: run })),
};
function drawFilters() {
  if (S.view === 'find') return drawSift();
  const f = S.facets, chosen = S.filters.filter(x => FILTERS.includes(x.field)), badge = $('#filter .n'), box = $('#filters');
  badge.hidden = !chosen.length || Boolean(named()); badge.textContent = chosen.length;
  const narrow = change => () => { change(); S.picked.clear(); closeDetail(); drawChips(); reload().catch(fail); };
  const put = (field, value) => { S.filters = S.filters.filter(x => x.field !== field); if (value) S.filters.push({ field, value }); };
  const now = field => S.filters.find(x => x.field === field)?.value || '', any = field => now(field).split(',').filter(Boolean);
  const one = (field, value) => narrow(() => put(field, now(field) === value ? '' : value));
  const some = (field, value) => narrow(() => put(field, (any(field).includes(value) ? any(field).filter(x => x !== value) : [...any(field), value]).join(',')));  // any of several
  const look = change => { change(); remember(); drawFilters(); drawLibrary(); }, sorted = change => { change(); remember(); drawFilters(); reload().catch(fail); };
  const { opts, group, flip } = controls;
  const [, , , up, down] = SORTS.find(([k]) => k === S.sort) || SORTS[0], stars = now('rating') === '5' ? 5 : +now('rating').slice(2), kinds = f.formats, least = 104, most = 216;
  const filled = v => `${100 * (v - least) / (most - least)}%`;
  const spots = () => [...box.querySelectorAll('button, input')], focus = box.contains(document.activeElement) ? spots().indexOf(document.activeElement) : -1;
  box.replaceChildren(...[
    h('div', { class: 'as' }, opts(2, '', [['Covers', S.layout === 'grid', () => look(() => { S.layout = 'grid'; }), 'grid'], ['List', S.layout === 'list', () => look(() => { S.layout = 'list'; }), 'list']]),
      S.layout === 'grid' && h('label', { class: 'sizing', title: 'Cover size' }, icon('grid'), h('input', { type: 'range', 'aria-label': 'Cover size', min: least, max: most, step: 4, value: S.cover, style: { '--at': filled(S.cover) }, oninput: e => { S.cover = +e.target.value; e.target.style.setProperty('--at', filled(S.cover)); drawCovers(); }, onchange: remember }), icon('grid'))),
    group('Sort by', h('button', { type: 'button', class: `turn${S.desc ? '' : ' up'}`, title: 'Turn the order around', onclick: () => sorted(() => { S.desc = !S.desc; }) }, S.desc ? down : up, icon('next')),
      opts(4, '', SORTS.map(([k, desc, t]) => [t, S.sort === k, () => sorted(() => { if (S.sort !== k) { S.sort = k; S.desc = desc; } else S.desc = !S.desc; })]))),
    h('div', { class: 'turns' }, flip('Books you\u2019re reading come first', S.current, () => sorted(() => { S.current = !S.current; })),
      f.categories.length > 0 && flip('Show folders', !unfolded.has('folders'), () => look(() => unfolded[unfolded.has('folders') ? 'delete' : 'add']('folders')))),
    h('hr', {}),
    group('Show only', null, opts(3, 'only states', Object.entries(STATUS).map(([v, t]) => [t, any('status').includes(v), some('status', v), STATES[v], f.status[v] || 0]))),
    group('Time to read', null, opts(3, 'only', Object.entries(LENGTHS).map(([v, [t]]) => [t, now('length') === v, one('length', v)]))),
    kinds.length > 1 && group('Format', null, opts(Math.min(4, kinds.length), 'only', kinds.map(x => [x.name.toUpperCase(), any('format').includes(x.name), some('format', x.name), null, x.count]))),
    h('div', { class: 'least', role: 'group', 'aria-label': 'Your rating' }, 'Your rating', h('div', { class: 'stars' }, stars > 0 && h('span', {}, stars === 5 ? '5 stars' : `${stars} and up`), [1, 2, 3, 4, 5].map(n => h('button', { type: 'button', 'aria-label': n === 5 ? '5 stars' : `${plural(n, 'star')} and up`, 'aria-pressed': String(stars >= n), onclick: one('rating', n === 5 ? '5' : `>=${n}`) }, icon('star'))))),
    h('footer', {}, h('span', {}, h('b', {}, (S.total || 0).toLocaleString()), S.total === f.total ? ` ${f.total === 1 ? 'book' : 'books'}` : ` of ${plural(f.total, 'book')}`), chosen.length > 0 && h('button', { type: 'button', onclick: narrow(() => { S.filters = S.filters.filter(x => !chosen.includes(x)); }) }, 'Clear filters')),
  ].filter(Boolean));
  if (focus >= 0) spots()[focus]?.focus();
}

// The same menu in Discover, for books that aren't in the library.
function drawSift() {
  const { opts, group, flip } = controls, box = $('#filters'), badge = $('#filter .n'), { sift } = explore.S, put = (k, v) => () => explore.sift({ [k]: sift[k] === v ? '' : v });
  const chosen = Object.entries(sift).filter(([k, v]) => v && k !== 'order').length, one = (k, all) => all.map(([v, text]) => [text, sift[k] === v, put(k, v)]);
  badge.hidden = !chosen; badge.textContent = chosen;
  const spots = () => [...box.querySelectorAll('button, input, select')], focus = box.contains(document.activeElement) ? spots().indexOf(document.activeElement) : -1;
  box.replaceChildren(...[
    group('Sort by', null, opts(4, '', [['', 'Best match'], ['rating', 'Top rated'], ['read', 'Most read'], ['new', 'Newest']].map(([v, text]) => [text, sift.order === v, () => explore.sift({ order: v })]))),
    h('div', { class: 'turns' }, flip('Hide books I have', sift.new, () => explore.sift({ new: !sift.new })),
      h('label', {}, 'Theme', h('select', { onchange: e => explore.sift({ theme: e.target.value }) }, h('option', { value: '', selected: !sift.theme }, 'Any theme'), (S.facets?.themes || []).map(x => h('option', { value: x, selected: x === sift.theme }, x))))),
    h('hr', {}),
    group('Kind', null, opts(2, 'only', one('kind', [['fiction', 'Fiction'], ['fact', 'Non-fiction']]))),
    group('Time to read', null, opts(3, 'only', one('length', Object.entries(LENGTHS).map(([v, [text]]) => [v, text])))),
    group('Published', null, opts(3, 'only', one('age', [['new', 'Last 5 years'], ['modern', 'Since 2000'], ['old', 'Before 2000']]))),
    h('div', { class: 'least', role: 'group', 'aria-label': 'Readers gave it' }, 'Readers gave it', h('div', { class: 'stars' }, sift.stars > 0 && h('span', {}, `${sift.stars} and up`), [1, 2, 3, 4].map(n => h('button', { type: 'button', 'aria-label': `${plural(n, 'star')} and up`, 'aria-pressed': String(sift.stars >= n), onclick: () => explore.sift({ stars: sift.stars === n ? 0 : n }) }, icon('star'))))),
    explore.sifted() && h('footer', {}, h('span', {}, explore.S.results ? plural(explore.S.results.length, 'book') : 'Looking'), h('button', { type: 'button', onclick: () => explore.sift({ order: '', theme: '', kind: '', length: '', age: '', stars: 0, new: false }) }, 'Clear filters')),
  ].filter(Boolean));
  if (focus >= 0) spots()[focus]?.focus();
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
function deleteCategory(c, then) {
  dialog(`Delete \u201c${c.name}\u201d?`, h('p', {}, 'Its books stay in your library. The categories inside it move up a level.'), { save: 'Delete category', onsave: async () => { await api(`/api/categories/${c.id}`, { method: 'DELETE' }); then?.(); S.filters = []; go('library'); } });
}
function categoryDialog(c, then, within = null) {
  const name = h('input', { value: c?.name || '', maxlength: 80 }), all = S.facets.categories, at = all.indexOf(c);
  // A category can't go inside itself or anything below it.
  let end = at + 1;
  while (c && all[end]?.depth > c.depth) end++;
  const inside = c ? new Set(all.slice(at, end)) : new Set(), here = within ?? (!c && S.view === 'library' && S.filters[0]?.field === 'category' ? +S.filters[0].value : null);
  const parent = h('select', {}, h('option', { value: '' }, 'Nothing'), all.filter(x => !inside.has(x)).map(x => h('option', { value: x.id, selected: x.id === (c ? c.parent : here) }, `${'\u2003'.repeat(x.depth)}${x.name}`)));
  const now = c?.colour || COLOURS[all.length % COLOURS.length];
  const swatches = h('div', { class: 'swatches', role: 'radiogroup', 'aria-label': 'Colour' }, COLOURS.map(k => h('label', { class: k, title: k }, h('input', { type: 'radio', name: 'colour', value: k, checked: k === now, 'aria-label': k }), h('i'))));
  // Until one is picked, the symbol goes by the name, also while that is typed.
  let picked = SYMBOLS[c?.symbol] ? c.symbol : '';
  const byName = h('button', { type: 'button', class: 'link', onclick: () => { picked = ''; showSymbol(); } }, 'Match the name');
  const symbols = h('div', { class: 'symbols', role: 'radiogroup', 'aria-label': 'Symbol' }, Object.entries(SYMBOLS).map(([k, [label]]) => h('label', { title: label }, h('input', { type: 'radio', name: 'symbol', value: k, 'aria-label': label, onchange: () => { picked = k; showSymbol(); } }), h('i', {}, symbol(k)))));
  const showSymbol = () => { symbols.querySelector(`[value=${picked || symbolFor(name.value)}]`).checked = true; byName.hidden = !picked; };
  const paint = () => { symbols.className = `symbols ${swatches.querySelector(':checked').value}`; };
  name.addEventListener('input', showSymbol); swatches.addEventListener('change', paint); showSymbol(); paint();
  const tags = S.facets.tags.map(t => ({ ...t, box: h('input', { type: 'checkbox', checked: !!c && t.category === c.id }) }));
  const tagPicker = tags.length > 0 && h('details', { class: 'extras', open: tags.some(t => t.box.checked) }, h('summary', {}, 'Fill it by tag'), h('p', { class: 'hint' }, 'Every book with a ticked tag goes in this category by itself, now and later.'), tags.length > 15 && h('input', { placeholder: 'Find a tag', 'aria-label': 'Find a tag', oninput: e => { for (const t of tags) t.box.parentElement.hidden = !t.name.toLowerCase().includes(e.target.value.toLowerCase()); } }),
    h('div', { class: 'tagpick' }, tags.map(t => h('label', { title: t.category && t.category !== c?.id ? `Fills ${category(t.category)?.name} now` : t.name }, t.box, h('span', {}, tagName(t.name), h('i', {}, t.count))))));
  const el = dialog(c ? 'Edit category' : 'New category', [field('Name', name), h('div', { class: 'field' }, h('span', {}, 'Colour'), swatches), h('div', { class: 'field' }, h('span', { class: 'said' }, 'Symbol', byName), symbols), all.length > inside.size && field('Inside', parent), tagPicker], {
    save: c ? 'Save category' : 'Create category',
    left: c && h('button', { type: 'button', class: 'danger', onclick: () => deleteCategory(c, () => el.close()) }, 'Delete category'),
    onsave: async () => {
      const { id } = await api(`/api/categories${c ? `/${c.id}` : ''}`, { method: c ? 'PUT' : 'POST', json: { name: name.value, colour: swatches.querySelector(':checked').value, symbol: picked, parent: +parent.value || null } });
      const put = tags.filter(t => t.box.checked && t.category !== id).map(t => t.name), out = tags.filter(t => !t.box.checked && t.category === id).map(t => t.name);
      if (put.length) await api('/api/tags/category', { method: 'PUT', json: { tags: put, category: id } });
      if (out.length) await api('/api/tags/category', { method: 'PUT', json: { tags: out, category: null } });
      if (then) await then(id);
      await reload({ keep: true }); drawChips();
    },
  });
}
const tagsIn = id => S.facets.tags.filter(t => t.category === id);
// Which categories some books are in, in a small menu beside the button that asked. Every tick counts at once.
// It isn't inside the panel, which is drawn again after each tick.
let shutAt = 0;
function categoryMenu(from, ids, now = [], tags = []) {
  if (!from.hold && Date.now() - shutAt < 250) return;  // the press that closed it
  const mine = new Set(now), under = from.closest('#actions') ? '#actions' : '#detail';
  let last = Promise.resolve();
  const later = work => { last = last.then(work).then(() => reload({ keep: true })).catch(e => { fail(e); draw(); }); return last; };
  const put = (id, into) => later(async () => { await api(`/api/categories/${id}/books`, { method: 'POST', json: { ids, into } }); mine[into ? 'add' : 'delete'](id); });
  const row = c => {
    const through = tagsIn(c.id).filter(t => tags.includes(t.name)).map(t => t.name), box = h('input', { type: 'checkbox', checked: mine.has(c.id), onchange: () => put(c.id, box.checked) });
    return h('label', { class: `folder ${c.colour}`, style: { '--depth': c.depth }, title: through.length ? `Here because of the tag ${through.join(', ')}` : null }, box, icon('files'), h('span', {}, c.name), through.length > 0 && h('small', { class: 'hint' }, 'by tag'));
  };
  const list = h('div', { class: 'pick' }), name = h('input', { placeholder: 'New category', 'aria-label': 'New category', maxlength: 80 });
  const draw = () => list.replaceChildren(...S.facets.categories.map(row));
  const add = h('form', { onsubmit: e => {
    e.preventDefault();
    const called = name.value.trim();
    if (!called) return;
    name.value = '';
    later(async () => { const { id } = await api('/api/categories', { method: 'POST', json: { name: called, colour: COLOURS[S.facets.categories.length % COLOURS.length], parent: null } }); await api(`/api/categories/${id}/books`, { method: 'POST', json: { ids } }); mine.add(id); }).then(draw);
  } }, icon('plus'), name);
  draw();
  beside(from, 'Categories', under, list, add);
}
// The same, for the tags of one book.
function tagMenu(from, b) {
  if (!from.hold && Date.now() - shutAt < 250) return;
  const mine = new Set(b.tags), list = h('div', { class: 'pick' }), name = h('input', { placeholder: 'Find or add a tag', 'aria-label': 'Find or add a tag', maxlength: 80, oninput: () => draw() });
  let last = Promise.resolve();
  const save = () => { last = last.then(() => patch(b.id, { tags: [...mine] })); };
  const draw = () => { const look = name.value.trim().toLowerCase(), all = [...new Set([...mine, ...S.facets.tags.map(t => t.name), ...S.facets.themes])].filter(t => `${t} ${tagName(t)}`.toLowerCase().includes(look)).sort((x, y) => mine.has(y) - mine.has(x) || tagName(x).localeCompare(tagName(y)));
    list.replaceChildren(...all.slice(0, 200).map(t => { const box = h('input', { type: 'checkbox', checked: mine.has(t), onchange: () => { mine[box.checked ? 'add' : 'delete'](t); save(); } }); return h('label', { title: t }, box, h('span', {}, tagName(t))); })); };
  const add = h('form', { onsubmit: e => { e.preventDefault(); const t = name.value.trim(); if (!t) return; mine.add(S.facets.tags.find(x => x.name.toLowerCase() === t.toLowerCase())?.name || t); name.value = ''; save(); draw(); } }, icon('tag'), name);
  draw();
  beside(from, 'Tags', '#detail', list, add);
}
const move = moves({ picked: () => S.picked, open: () => S.detail });
const readings = readingList({ S, finishing: ids => move.finishing(ids), pick: (...a) => pick(...a), beside, common: b => common(b), filter, go, justShut: () => Date.now() - shutAt < 250, read: id => read(id), reload, takesBooks, marks: () => marks() });
// Beside what was pressed, or in a place that is there for it already, as in the right-click menu.
function beside(from, label, under, ...kids) {
  if (from.hold) return from.hold(label, kids);
  const spot = from.getBoundingClientRect();
  const box = h('div', { class: 'menu shelve', popover: 'auto', role: 'group', 'aria-label': label, onkeydown: e => { e.stopPropagation(); if (e.key === 'Escape') { e.preventDefault(); box.hidePopover(); $(`${under} .add`)?.focus(); } },
    ontoggle: e => { if (e.newState === 'closed') { shutAt = Date.now(); box.remove(); } } }, kids);
  document.body.append(box);
  box.showPopover();
  const { width, height } = box.getBoundingClientRect(), below = spot.bottom + 6;
  box.style.left = `${Math.max(12, Math.min(spot.left, innerWidth - width - 12))}px`;
  box.style.top = `${below + height <= innerHeight - 12 ? below : Math.max(12, spot.top - height - 6)}px`;
  box.querySelector('input')?.focus({ preventScroll: true, focusVisible: false });
}

function filter(fieldName, value) {
  S.filters = [{ field: fieldName, value }];
  return go('library');
}

function go(view, device = null) {
  move.stop(); S.view = view; S.device = device; S.quotes = null; S.files = []; S.picked.clear(); S.filesPicked.clear();
  closeDetail(); drawActions(); drawSections(); drawDocks(); drawChips(); $('#tools').replaceChildren();
  for (const s of ['#search', '#filter']) $(s).hidden = view !== 'library' && !(s === '#search' && on('sidesearch')) && !(s === '#filter' && view === 'find');
  drawWhere();
  if (view === 'library' || view === 'reading') return reload().catch(fail);
  if (view === 'highlights') drawHighlights().catch(fail);
  if (view === 'find') { drawFind(); api('/api/find/status').then(f => { S.finder = { ...S.finder, ...f }; }, () => {}); $('#tools .find input').focus(); if (S.hunt.on) openFind().catch(fail); }
  if (view === 'device') loadDevice().catch(fail);
  if (ideaView(view)) { content.replaceChildren(); ideaDraw(ideaView(view)); }
}

const chipName = f => f.field === 'list' ? S.facets?.lists.find(l => l.id === +f.value)?.name || 'List' : f.field === 'category' ? category(f.value)?.name || 'Category' : f.field === 'status' ? f.value.split(',').map(v => ({ ...STATUS, unread: STATUS[''] })[v]).join(' or ') : f.field === 'length' ? LENGTHS[f.value][0] : f.field === 'tag' ? `Tag: ${tagName(f.value)}` : f.field === 'format' ? f.value.toUpperCase().replaceAll(',', ' or ') : f.field === 'rating' ? f.value === '5' ? '5 stars' : `${plural(+f.value.slice(2), 'star')} and up` : f.value;
function drawChips() {
  const label = chipName;
  $('#add').hidden = S.view === 'find' || !!savedPages(named());  // posts come from Following or the browser
  $('#chips').replaceChildren(...(S.view !== 'library' || named() || waits() ? [] : S.filters.map(f => h('button', { 'aria-label': `Remove filter ${label(f)}`, onclick: () => { S.filters = S.filters.filter(x => x !== f); drawChips(); reload().catch(fail); } }, label(f), icon('close')))));
}

// -- library --------------------------------------------------------------------------------
// The folders above the books: every category in All books, and those inside the one that is open.
const tile = c => { const el = folderTile(c, { inside: S.facets.categories.filter(x => x.parent === c.id).length, open: () => { leaving(el); enter(c); } }); return takesBooks(lively(el, c), () => shelve(c, [...S.picked])); };
function folders() {
  const one = named(), c = one?.field === 'category' && category(one.value);
  $('#tools').replaceChildren(...c ? [h('button', { class: 'plain', onclick: () => categoryDialog(c) }, icon('pencil'), 'Edit')] : one?.field === 'list' ? savedPages(one) ? [h('button', { class: 'plain', onclick: web.setUp }, 'Save from your browser')] : readings.tools(S.facets.lists.find(l => l.id === +one.value) || {}) : []);
  const want = waits() && S.filters.length === 1 && S.toRead?.parts.find(p => p.key === 'want'), by = want && new Map(S.toRead.books.map(b => [b.id, b]));
  const held = want ? S.facets.categories.filter(x => want.folders?.[x.id]).map(x => { const ids = want.folders[x.id], mine = ids.map(i => by.get(i)).filter(Boolean); return { ...x, count: ids.length, read: 0, best: null, books: mine.sort((a, b) => !a.cover - !b.cover).slice(0, 3) }; }) : [];
  if (held.length) return [folderRow('want', held.map(x => folderTile(x, { open: () => { S.filters = [{ field: 'status', value: 'want' }, { field: 'category', value: String(x.id) }]; go('library'); } }))), h('hr', { class: 'divide' })];
  if (S.text || (S.filters.length && !c) || !S.facets.total || (!c && unfolded.has('folders') && S.facets.categories.length)) return [];
  const mine = S.facets.categories.filter(x => x.parent === (c ? c.id : null));
  return mine.length > 0 || !c ? [folderRow(c ? c.id : '', mine.length ? mine.map(tile) : newFolderTile(() => categoryDialog())), h('hr', { class: 'divide' })] : [];
}
// What a search finds inside the books goes under the books it finds.
const within = insideBooks({ text: () => S.text, among, here: () => S.view === 'library', show: id => openDetail(id).catch(fail), closed: () => reload({ keep: true }).catch(fail), drawn: () => drawInside() });
function drawInside() {
  if (S.view !== 'library' || !S.facets) return;
  content.querySelectorAll(':scope > :is(.inside, .to-inside, .no-title)').forEach(el => el.remove());
  const part = within.part(), empty = content.querySelector(':scope > .empty');
  if (empty) empty.hidden = Boolean(within.waiting() || part && within.any());
  if (part) content.append(part);
  if (part && within.any() && empty) part.before(h('p', { class: 'hint no-title' }, 'No title, author or tag matches.'));
  if (within.any() && S.total > 16) content.prepend(within.jump());
}
function drawLibrary() { drawBooks(); drawInside(); }
let folderWas;
function drawBooks() {
  // Books move to their new places, but not in and out of folders, which have a way of their own.
  const place = named()?.field === 'category' ? named().value : '', after = place === folderWas && move.glide(); folderWas = place;
  if (after) queueMicrotask(after);  // once the page is scrolled to where it will stay
  packing(content);
  const inside = named()?.field === 'category', banner = folders();
  if (!S.books.length) {
    drawActions();
    const none = !S.facets.total;
    if (inside && !none) return content.replaceChildren(...banner, h('div', { class: 'empty' }, h('h2', {}, 'Nothing in here yet'), h('p', {}, 'Drag books onto this category in the sidebar.')));
    if (openList() && !none) return content.replaceChildren(h('div', { class: 'empty' }, h('h2', {}, 'Nothing here yet'), savedPages(named()) ? h('p', {}, 'Press Read later on a post in Following, or save a page from your browser.') : [h('p', {}, 'Pick books from your library, or find new ones in Discover.'), h('div', { class: 'row-of' }, h('button', { class: 'primary', onclick: addHere }, 'Add books'))]));
    content.replaceChildren(h('div', { class: 'empty' },
      h('h2', {}, none ? 'Your library is empty' : 'No books match'),
      h('p', {}, none ? 'Drag some books onto this window, or choose them. Quire makes copies, so your originals stay where they are.'
        : 'Try fewer words, or clear the search to see everything.'),
      h('div', { class: 'row-of' }, none ? [h('button', { class: 'primary', onclick: () => addDialog() }, 'Add books'), h('button', { onclick: () => welcome.start() }, 'Set up Quire')]
        : h('button', { onclick: () => { S.text = ''; S.filters = []; $('#search input').value = ''; drawChips(); reload().catch(fail); } }, 'Clear search'))));
    return;
  }
  if (S.layout === 'grid') content.replaceChildren(...banner, h('div', { class: 'grid', role: 'listbox', 'aria-label': 'Books', 'aria-multiselectable': 'true' }, S.books.map(keptCard)));
  else content.replaceChildren(...banner, h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, h('input', { type: 'checkbox', 'aria-label': 'Select all', onchange: e => e.target.checked ? pickAll() : clearPick() })),
    h('th', {}, 'Title'), h('th', { class: 'hide-s' }, 'Author'), h('th', { class: 'hide-s' }, 'Series'), on('ledger') && h('th', { class: 'hide-s num' }, 'Added'), h('th', { class: 'num wide' }, 'Formats'))), h('tbody', {}, S.books.map(row))));
  rove();
  marks();
  arrive(content, inside ? +named().value : S.text || S.filters.length ? undefined : null);
}

const seriesOf = b => b.series && `${b.series}${b.series_index != null ? ` ${b.series_index}` : ''}`;
function common(b) {
  return {
    'data-id': b.id, tabindex: -1, draggable: 'true',
    onclick: e => click(e, b), ondblclick: () => { clearTimeout(opener); S.opening = null; read(b.id); },
    onkeydown: e => { if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); if (e.key === ' ') toggle(b.id); else { S.opening = b.id; choose(b.id); openDetail(b.id).then(() => $('#detail .main-actions button')?.focus()).catch(fail); } } },
    ondragend: () => { if (S.lone) clearPick(); S.lone = false; },
    ondragstart: e => { S.lone = !S.picked.has(b.id); if (S.lone) { closeDetail(); choose(b.id); } e.dataTransfer.setData('application/x-quire', '1'); e.dataTransfer.effectAllowed = 'copy'; },
  };
}
// A book that hasn't changed keeps its card, so that its cover never blinks from one page to the next.
const cards = new Map();
function keptCard(b) {
  const now = JSON.stringify(b), had = cards.get(b.id);
  if (had?.now === now) return had.el;
  if (cards.size > 3000) cards.clear();
  const el = card(b);
  cards.set(b.id, { now, el });
  return el;
}
function card(b) {
  return h('article', { class: 'card', role: 'option', 'aria-label': [b.title, b.authors.join(', ') || 'unknown author', b.status && STATUS[b.status]].filter(Boolean).join(', '), ...common(b) },
    h('div', { class: 'art' }, h('div', { class: 'frame' }, coverOf(b), b.formats.length && b.formats.every(f => f.drm) ? h('span', { class: 'badge lock' }, 'Locked') : b.status && b.status !== 'want' && h('span', { class: `badge ${b.status}` }, b.status === 'reading' && b.place?.percent >= 1 ? `${STATUS.reading} ${whole(b.place.percent)}` : STATUS[b.status]), b.new && h('span', { class: 'new-dot', title: 'New', role: 'img', 'aria-label': 'New' }), gather('card', b))),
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
  S.opening = b.id;
  choose(b.id);
  const open = () => openDetail(b.id).catch(e => { S.opening = null; fail(e); });
  if (S.detail || e.clientX < innerWidth - 380) return open();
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
    } else { const tick = el.querySelector('input'); if (tick) tick.checked = on; }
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
  // One book has its details instead. Among covers the bar is only for several.
  bar.hidden = !['library', 'reading'].includes(S.view) || !ids.length || (ids.length === 1 && (S.layout === 'grid' || S.view === 'reading' || [S.detail, S.opening].includes(ids[0])));
  if (bar.hidden) return;
  const [send, ...others] = sendButtons(ids);
  bar.replaceChildren(h('b', {}, `${plural(ids.length, 'book')} selected`), send, h('button', { onclick: () => bulkEdit(ids) }, 'Edit details'), h('button', { onclick: e => categoryMenu(e.currentTarget, ids) }, 'Categories'), h('button', { onclick: e => readings.listMenu(e.currentTarget, ids) }, 'Lists'),
    ...menu('More', [...others, h('button', { onclick: () => exportDialog(ids) }, 'Save copies'), h('button', { onclick: () => convertDialog(ids) }, 'Convert'), ...gather('bulk', ids), h('button', { class: 'danger', onclick: () => remove(ids) }, 'Delete')]),
    h('button', { class: 'icon', 'aria-label': 'Clear selection', title: 'Clear selection', onclick: clearPick }, icon('close')));
}

// First what somebody would press, then the rest. A book that is on the Kindle already says so in place of the first, and can be sent again from the rest.
function sendButtons(ids, books = S.books.filter(b => ids.includes(b.id))) {
  const there = d => { const on = books.filter(b => b.aboard?.some(a => !d || a.device === d.id || a.name === d.name)).map(b => b.id); return [on, ids.filter(i => !on.includes(i))]; };
  const live = S.devices.filter(d => !d.problem), first = [], again = [];
  const add = (d, run) => {
    const [on, left] = there(d), some = on.length ? `${left.length} ` : '', name = d?.name || 'Kindle';
    if (left.length) first.push(h('button', { onclick: () => run(left) }, `Send ${some}to ${name}`));
    if (on.length) again.push(h('button', { onclick: () => run(ids) }, left.length ? `Send all ${ids.length} to ${name}` : d ? `Send again to ${name}` : 'Send again'));
  };
  for (const d of live) add(d, list => job(`/api/devices/${d.id}/send`, { ids: list }));
  if (!live.length) add(null, sendWireless);
  if (first.length) first[0].className = 'primary';
  else first.push(h('span', { class: 'aboard' }, icon('check'), `On your ${books.every(b => b.aboard.every(a => a.kind === 'kobo')) ? 'Kobo' : 'Kindle'}`));
  return [...first, ...again, ...live.length ? [h('button', { onclick: () => sendWireless(ids) }, 'Send another way')] : []];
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
      : way('Email', 'Books arrive over Wi-Fi, with no cable. You set it up once, in about five minutes.', act('Set up email', () => mailDialog(ids), plugged)),
    way('Amazon\u2019s page', 'Opens in your browser next to a folder with the files ready to drag in. Up to 200 MB.', act('Open page', () => job('/api/amazon', { ids })))), { cancel: 'Close' });
  if (!plugged) { S.waiting = { ids, el }; el.addEventListener('close', () => { S.waiting = null; }); }
}

// -- details ------------------------------------------------------------------------------------
let detailLoad = 0;
// What Open Library knows of a book, laid out like the books in Discover. It comes a moment later the first time, and is kept after that.
const readerNotes = new Map();
function known(b, full) {
  const key = `${b.id} ${b.title}`, year = +b.pubdate?.slice(0, 4) || null, own = plain(b.description), parts = {};
  for (const k of ['figures', 'opening', 'text', 'shelf', 'others', 'bars', 'out']) parts[k] = h('div', { class: 'more-of-it' });
  const put = (k, ...kids) => parts[k].replaceChildren(...kids.flat().filter(Boolean));
  function fill() {
    const r = readerNotes.get(key), x = { ...r, id: b.id, key: r?.key || `own ${b.id}`, title: b.title, authors: b.authors, themes: r?.themes || [] }, about = own || plain(r?.about || '');
    const { opening, shelf, others, bars, out } = explore.around(x, full, () => { if (S.detail === b.id) fill(); });
    const took = b.x?.edges ? b.x.edges.words / b.x.edges.speed : r?.pages && r.pages * 275 / (S.facets?.speed || 240);
    put('figures', vitals({ rating: r?.rating, rated: r?.rated, pages: r?.pages || b.x?.edges && Math.round(b.x.edges.words / 2750) * 10, rough: !r?.pages, minutes: took, year: year || r?.year }));
    put('opening', opening); put('shelf', shelf); put('others', others); put('bars', full && bars); put('out', out);
    put('text', about ? explore.told(x, about, full, fill, !own && r?.source) : !r ? explore.waiting() : !r.first && explore.nothing());
  }
  if (!readerNotes.has(key)) api(`/api/books/${b.id}/readers`).then(r => readerNotes.set(key, r), () => ({})).then(() => { if (!readerNotes.has(key) && !own) put('text'); else fill(); });
  fill();
  return parts;
}
// A rating shows at once, and the panel isn't drawn again for it.
function starsOf(b) {
  const el = h('div', { class: 'stars', role: 'group', 'aria-label': 'Your rating' }, [1, 2, 3, 4, 5].map(n => h('button', { 'aria-label': plural(n, 'star'), onclick: () => rate(b.rating === n ? 0 : n) }, icon('star'))));
  const show = () => [...el.children].forEach((x, i) => x.setAttribute('aria-pressed', String(b.rating > i)));
  async function rate(n) {
    const was = b.rating;
    b.rating = n; show();
    try { await api(`/api/books/${b.id}`, { method: 'PATCH', json: { rating: n } }); await reload({ keep: true, panel: false }); } catch (e) { b.rating = was; show(); fail(e); }
  }
  show();
  return el;
}
// A book is new until somebody has opened it, or for a month.
function seen(b) {
  b.new = false; api(`/api/books/${b.id}/seen`, { method: 'POST', json: {} }).catch(() => {});
  for (const x of S.books) if (x.id === b.id) x.new = false;
  content.querySelectorAll(`.card[data-id="${b.id}"] .new-dot`).forEach(el => el.remove());
}
async function openDetail(id, ready) {
  const mine = ++detailLoad;
  await pad?.save();  // so that what comes back has it
  const b = ready || await api(`/api/books/${id}`), box = $('#detail');
  if (mine !== detailLoad) return;
  const again = S.detail === id, spots = () => [...box.querySelectorAll('button, select, textarea')], spot = again ? spots().indexOf(document.activeElement) : -1, top = again ? box.scrollTop : 0;
  if (!again) explore.fold();
  S.detail = id; S.found = null; S.opening = null;
  if (b.new) seen(b);
  const locked = b.formats.length && b.formats.every(f => f.drm);
  const link = (text, k, v) => h('button', { class: 'link', onclick: () => filter(k, v ?? text) }, text);
  const [send, ...others] = sendButtons([id], [b]), inside = b.categories.map(category).filter(Boolean), tags = b.tags;
  box.hidden = false;
  const full = S.full, cover = coverOf(b, true);
  box.classList.toggle('full', full);
  const more = known(b, full);
  const bar = h('div', { class: 'top' }, full && h('button', { class: 'goback', onclick: () => deeper(false) }, icon('back'), 'Back'), h('button', { class: 'icon', 'aria-label': 'Edit details', title: 'Edit details', onclick: () => editDialog(b) }, icon('pencil')),
      menu('More', [...others, ...gather('detailActions', b), h('button', { onclick: () => exportDialog([id]) }, 'Save a copy'), b.formats.some(f => !f.drm && !['pdf', 'kfx'].includes(f.format)) && h('button', { onclick: () => convertDialog([id]) }, 'Convert'),
        h('button', { onclick: () => api(`/api/books/${id}/reveal`, { method: 'POST', json: {} }).catch(fail) }, 'Show in folder'), h('button', { class: 'danger', onclick: () => remove([id]) }, 'Delete')])),
    back = h('div', { class: 'back', 'aria-hidden': 'true' }, coverOf(b, true)),
    front = h('div', { class: 'front' }, full ? b.cover ? h('button', { class: 'lift', 'aria-label': `Look at the cover of ${b.title}`, title: 'Look at the cover', onclick: () => closeup(cover, cover.src, b.title) }, cover) : cover : h('button', { class: 'deeper', 'aria-label': `Open the page for ${b.title}`, title: 'Open its page', onclick: () => deeper(true) }, cover)),
    who = h('div', { class: 'who' }, h('h2', {}, b.title),
    h('p', { class: 'by' }, face(b.authors[0]), b.authors.length ? b.authors.flatMap((a, i) => [i ? ', ' : '', link(a, 'author')]) : 'Unknown author'),
    b.series && h('p', {}, link(seriesOf(b), 'series', b.series))),
    actions = h('div', { class: 'main-actions' }, locked ? h('p', { class: 'hint' }, 'This book is locked with DRM. It opens only in the app or on the device it was bought for.')
      : h('button', { onclick: () => read(id), title: b.place?.kindle ? 'From your place on the Kindle' : null }, !(b.place?.percent > 0) ? 'Read' : b.place.percent >= (b.place.kindle ? 98 : 100) ? 'Read again' : 'Continue'), send),
    strip = kids => kids.length > 0 && sideways(h('div', { class: 'strip' }, kids)),
    // What a book is filed under reads as words with a coloured mark, as in the sidebar.
    under = [h('div', { class: 'filed' }, strip(inside.map(c => h('button', { class: `folder ${c.colour}`, title: `Open ${c.name}`, onclick: () => enter(c) }, icon('files'), c.name))),
      h('button', { class: 'add', 'aria-label': 'Change categories', title: 'Change categories', onclick: e => categoryMenu(e.currentTarget, [id], b.categories, b.tags) }, icon('plus'), !inside.length && 'Category')),
    h('div', { class: 'filed' }, strip(tags.map(t => h('button', { class: 'theme', style: tint(t) || {}, title: `Every book tagged \u201c${t}\u201d`, onclick: () => filter('tag', t) }, icon('tag'), tagName(t)))),
      h('button', { class: 'add', 'aria-label': 'Change tags', title: 'Change tags', onclick: e => tagMenu(e.currentTarget, b) }, icon('plus'), !tags.length && 'Tag')),
    h('div', { class: 'filed' }, strip(S.facets.lists.filter(l => b.lists.includes(l.id)).map(l => h('button', { title: `Open ${l.name}`, onclick: () => filter('list', String(l.id)) }, icon('list'), l.name))),
      h('button', { class: 'add', 'aria-label': 'Change lists', title: 'Change lists', onclick: e => readings.listMenu(e.currentTarget, [id], b.lists) }, icon('plus'), !b.lists.length && 'List'))],
    facts = h('div', { class: 'facts' }, fact('Status', h('select', { 'aria-label': 'Reading status', onchange: e => patch(id, { status: e.target.value }) }, Object.entries(STATUS).map(([v, t]) => h('option', { value: v, selected: v === b.status }, t)))), fact('Your rating', starsOf(b)),
      b.kindle ? fact(`On your ${b.kindle.device}`, onKindle(b.kindle)) : b.place?.percent > 0 && b.status !== 'read' && fact('Progress', `${whole(b.place.percent)} read`), gather('detail', b)),
    notes = notesOf(b), marks = b.clippings.some(c => c.text),
    quotes = (marks || full) && h('div', { class: 'page' }, h('h3', {}, 'Highlights', full && marks && h('a', { class: 'link', title: 'Saves them as a Markdown file', href: `/api/clippings.md?book=${id}`, download: 'highlights.md' }, 'Export')),
      marks ? inOrder(b.clippings).map(c => quote(c, lookUp)) : h('p', { class: 'hint' }, 'What you highlight in this book shows up here.')),
    extras = h('details', { class: 'extras', open: full || S.extras, ontoggle: e => { if (!full) S.extras = e.target.open; } }, h('summary', {}, 'About this file'),
    h('dl', {}, ...[['Publisher', b.publisher], ['Language', b.language], ...Object.entries(b.identifiers).map(([k, v]) => k === 'url' && /^https?:/.test(v) ? ['Web page', h('a', { href: v, target: '_blank', rel: 'noopener noreferrer' }, v.replace(/^https?:\/\/(www\.)?/, ''))] : [k.toUpperCase(), v]), ['Added', new Date(b.added).toLocaleDateString()]]
      .filter(x => x[1]).flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])),
    h('div', {}, b.formats.map(f => h('div', { class: 'file' }, h('b', {}, f.format.toUpperCase()), h('span', {}, size(f.size) + (f.drm ? ', locked' : '')),
      b.formats.length > 1 && h('button', { class: 'icon', 'aria-label': `Remove ${f.format.toUpperCase()} file`, onclick: () => dialog(`Remove the ${f.format.toUpperCase()} file?`, h('p', {}, 'The book and its other files stay. The removed file goes to Quire\u2019s trash.'), { save: 'Remove file', onsave: async () => { const { tokens } = await api(`/api/books/${id}/files/${f.format}`, { method: 'DELETE' }); await reload({ keep: true }); toast(`${f.format.toUpperCase()} file moved to trash`, { action: 'Undo', run: () => restore(tokens) }); } }) }, icon('close'))))));
  box.replaceChildren(...(full ? [bar, back, h('div', { class: 'spread' }, h('div', { class: 'side' }, front, actions, more.figures, facts, more.bars, more.out, extras), h('div', { class: 'main' }, who, h('div', { class: 'under' }, under), more.opening, more.text, notes, quotes, more.shelf, more.others))]
    : [bar, h('div', { class: 'hero' }, back, front, who), more.opening, more.figures, actions, more.text, h('div', { class: 'under' }, under), facts, notes, quotes, more.shelf, more.others, extras, more.out]).filter(Boolean));
  pad.fit();
  box.scrollTop = top;
  fillPages(id, b.clippings);
  if (spot >= 0) spots()[spot]?.focus({ preventScroll: true });
  drawActions();
}
// A book from Discover, in the same panel.
async function openFound(b) {
  const box = $('#detail'), again = S.found === b, top = again ? box.scrollTop : 0;
  await pad?.save();
  detailLoad++; S.detail = null; S.found = b;
  box.hidden = false; box.classList.toggle('full', S.full);
  if (b.post) web.draw(box, b); else explore.draw(box, b, S.full);
  box.scrollTop = top;
  for (const el of content.querySelectorAll('.pickable')) el.classList.toggle('on', el.dataset.key === b.key);
}
// Between the panel and the book's own page. It is the same panel, laid out wider, and the cover grows from one place to the other.
let deepening = 0;
async function deeper(full) {
  const id = S.detail, look = S.found, root = document.documentElement, mine = ++deepening;
  const draw = async b => { S.full = full; await (look ? openFound(look) : openDetail(id, b)); $('#detail').scrollTop = 0; $(full ? '#detail .goback' : '#detail .deeper')?.focus({ preventScroll: true, focusVisible: false }); };
  if (id === null && !look) return;
  if (!document.startViewTransition || document.hidden || matchMedia('(prefers-reduced-motion: reduce)').matches) return draw().catch(fail);
  await pad?.save();
  let b;
  try { b = look || await api(`/api/books/${id}`); } catch (e) { return fail(e); }  // before the page is held still, so that it moves at once
  if (mine !== deepening || S.detail !== id || S.found !== look) return;
  root.classList.add('deepening'); root.dataset.way = full ? 'in' : 'out';
  await document.startViewTransition(() => draw(b).catch(fail)).finished.catch(() => {});
  if (mine === deepening) { root.classList.remove('deepening'); delete root.dataset.way; }
}
// The person's own notes about a book. They are saved as they are typed, one save after another so that the last one wins.
let pad = null;
function notesOf(b) {
  if (pad?.id === b.id && (pad.unsaved() || pad.el.contains(document.activeElement))) return pad.el;  // the panel is drawn again while somebody writes
  pad?.save();
  let kept = b.notes.text, timer, line = Promise.resolve();
  const day = at => `Edited ${new Date(at).toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' })}`;
  const said = h('small', { 'aria-live': 'polite' }, b.notes.updated && day(b.notes.updated));
  const text = h('textarea', { rows: 1, maxlength: 200000, placeholder: 'What do you want to remember?', 'aria-label': `Your notes on ${b.title}`, value: kept,
    oninput: () => { fit(); said.textContent = ''; clearTimeout(timer); timer = setTimeout(save, 500); }, onblur: () => save() });
  const fit = () => { text.style.height = 'auto'; text.style.height = `${text.scrollHeight + 2}px`; };
  const unsaved = () => text.value !== kept;
  function save() {
    clearTimeout(timer);
    return line = line.then(async () => {
      const now = text.value;
      if (now === kept) return;
      try { await api(`/api/books/${b.id}/notes`, { method: 'PUT', json: { text: now }, keepalive: now.length < 15000 }); kept = now; if (!unsaved()) said.textContent = now.trim() ? 'Saved' : ''; }
      catch (e) { said.textContent = 'Not saved'; fail(e); }
    });
  }
  pad = { id: b.id, unsaved, save, fit, el: h('section', { class: 'notes' }, h('header', {}, h('h3', {}, 'Notes'), said), text) };
  return pad.el;
}
addEventListener('pagehide', () => { pad?.save(); });
const whole = n => `${n > 0 && n < 1 ? 'under 1' : Math.floor(n)}%`;
function onKindle(k) {
  const day = k.read_at && new Date(k.read_at).toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' });
  const text = `${[k.percent != null ? `${whole(k.percent)} read` : 'opened', day && `last opened ${day}`].filter(Boolean).join(', ')}${k.furthest > k.percent + 2 ? `. Furthest page: ${whole(k.furthest)}` : ''}`;
  return text[0].toUpperCase() + text.slice(1);
}
function closeDetail() { explore.fold(); pad?.save(); detailLoad++; clearTimeout(opener); S.opening = null; S.detail = null; S.found = null; S.full = false; content.querySelector(':is(.pickable, .post).on')?.classList.remove('on'); const box = $('#detail'); box.hidden = true; setTimeout(() => box.hidden && box.replaceChildren(), 340); }  // emptied once it has slid away
async function patch(id, changes) { const then = changes.status === 'read' ? move.finishing([id]) : () => {}; try { await api(`/api/books/${id}`, { method: 'PATCH', json: changes }); await reload({ keep: true }); then(); } catch (e) { fail(e); } }
let looking = false;
async function lookUp(c) {
  if (looking) return;
  looking = true;
  try { const to = await api(`/api/clippings/${c.id}/place`); await openReader(to.book, () => reload({ keep: true }).catch(fail), { ...to, from: S.view === 'highlights' && 'Highlights' }); } catch (e) { fail(e); }
  looking = false;
}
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
  const add = h('input'), gone = h('input'), author = h('input'), series = h('input'), status = h('select', {}, h('option', { value: '-' }, 'Leave as it is'), Object.entries(STATUS).map(([v, t]) => h('option', { value: v }, t)));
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
  const el = dialog('Trash', items.length ? h('div', { class: 'bin' }, items.map(t => {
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
  })) : h('p', {}, 'The trash is empty.'), { cancel: 'Close', wide: true, left: items.length > 0 && h('button', { type: 'button', class: 'danger', onclick: () => dialog('Empty the trash?', h('p', {}, `${plural(items.length, 'deleted item')} will be erased. This can\u2019t be undone.`), { save: 'Empty trash', onsave: async () => { await api('/api/trash/empty', { method: 'POST', json: {} }); el.close(); } }) }, 'Empty trash') });
}

function convertDialog(ids) {
  const to = h('select', {}, h('option', { value: 'azw3' }, 'AZW3, for Kindles before 2024'), h('option', { value: 'mobi' }, 'MOBI, for Kindles from 2024 on'), h('option', { value: 'epub' }, 'EPUB, for most other readers and Send to Kindle'));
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
// What Add books adds to: the list that is open, or else the library.
function openList() {
  const f = waits() ? S.filters[0] : named(), l = f?.field === 'list' && S.facets?.lists.find(x => x.id === +f.value);
  return l ? readings.onto(l) : f?.field === 'status' && ['want', 'read'].includes(f.value) ? readings.status(f.value, f.value === 'read' ? 'Completed' : STATUS.want) : null;
}
const pick = picker({ files: l => addDialog(l), posts: () => readLater() ? `-list:${readLater().id}` : '', gather: (books, then) => explore.gather(books, then, () => toast('Add your Z-Library login to get the books you picked.', { action: 'Add login', run: () => loginDialog(), sticky: true })),
  // Whether books can be fetched, now or once the search has been set up. It asks for the login when that is missing.
  ready: async () => { await openFind(); if (S.finder.needs_login) await new Promise(done => loginDialog().addEventListener('close', done)); return !S.finder.needs_login; } });
const addHere = () => { const l = openList(); if (l) pick(l); else addDialog(); };
// list: what is added goes on it too.
function addDialog(list) {
  let send = false;
  const then = list && (ids => ids.length && list.put(ids).catch(fail)), files = h('input', { type: 'file', multiple: true, hidden: true, accept: BOOKS, onchange: () => { if (files.files.length) { (send ? uploadAndSend : upload)([...files.files], undefined, then); el.close(); } } }), choose = sends => { send = sends; files.click(); };
  const [input, folder] = folderField('Or add a whole folder', 'A calibre library keeps its details, tags and covers.');
  input.setAttribute('aria-label', 'Folder');
  const links = h('textarea', { rows: 3, placeholder: 'https://', 'aria-label': 'Links', spellcheck: 'false' });
  const el = dialog(list ? `Add to ${list.name}` : 'Add books', [h('div', { class: 'row-of' }, h('button', { type: 'button', class: 'primary', onclick: () => choose(false) }, 'Choose files'), h('button', { type: 'button', onclick: () => choose(true) }, `Choose and send to ${destination()?.name || 'Kindle'}`), files),
    h('div', { class: 'field' }, h('span', {}, 'Or paste links to essays and articles'), links, h('small', { class: 'hint' }, 'One on each line. You can also paste them anywhere in the library.'),
      h('div', { class: 'row-of' }, h('button', { type: 'button', onclick: async () => { if (await addLinks(links.value, then)) el.close(); } }, 'Add links'))), folder],
    { save: 'Add folder', quiet: true, onsave: () => start('/api/import/path', { path: input.value }, then) });
}

// Web pages become books, in the category on show or else in Essays.
async function addLinks(text, then) {
  const only = S.view === 'library' && S.filters.length === 1 && S.filters[0].field === 'category' ? Number(S.filters[0].value) : null;
  try { await start('/api/import/links', { text, category: only }, then); return true; } catch (e) { fail(e); return false; }
}
const allLinks = text => /^\s*https?:\/\/\S+(\s+https?:\/\/\S+)*\s*$/i.test(text);
// A Mac only offers to paste outside a text field when the page says it wants that.
if (mac) addEventListener('beforepaste', e => { if (S.view === 'library' && !e.target.closest?.('input, textarea, [contenteditable]')) e.preventDefault(); });
addEventListener('paste', e => {
  const text = e.clipboardData?.getData('text/plain') || '', field = e.target.closest?.('input, textarea, [contenteditable]');
  if (!allLinks(text) || readerOpen() || document.querySelector('dialog[open]') || (field && field !== $('#search input'))) return;
  e.preventDefault();
  addLinks(text);
});

// Where books added to be sent go: a plugged-in Kindle first, then the Kindle's email address, then any other device.
function destination() {
  const ready = S.devices.filter(d => !d.problem), kindle = ready.filter(d => d.profile === 'kindle');
  return kindle.find(d => d.connection !== 'folder') || kindle[0] || (S.email && { id: 'email', name: S.email }) || ready[0] || null;
}
const uploadAndSend = (files, _, then) => upload(files, destination()?.id || 'ask', then);
// Books that were added while nothing was connected. A Kindle may have been plugged in since.
function deliver(ids) {
  const to = destination();
  if (!ids.length) return;
  if (to) job(to.id === 'email' ? '/api/email' : `/api/devices/${to.id}/send`, { ids }); else sendWireless(ids);
}

async function upload(files, to, then) {
  const note = toast(`Copying ${plural(files.length, 'file')}`, { sticky: true });
  let all = false, left = 0;
  const got = [], done = () => { if (all && !left) deliver([...new Set(got)]); };
  try {
    let batch = [], weight = 0;  // batches keep any single request to a sensible size
    const flush = async () => { if (!batch.length) return; const form = new FormData(); batch.forEach(f => form.append('files', f, f.name)); batch = []; weight = 0; if (to && to !== 'ask') form.append('send', to); const { job: j } = await api('/api/import', { method: 'POST', form }); if (to === 'ask') left++; if (then || to === 'ask') S.after.set(j.id, ids => { then?.(ids); if (to === 'ask') { got.push(...ids); left--; done(); } }); track(j); };
    if (files.some(f => f.size > 1e9)) throw new Error('One of those files is over 1 GB. Put it in a folder and use Add books, then Add folder.');
    for (const f of files) { if (weight + f.size > 5e8 || batch.length >= 100) await flush(); batch.push(f); weight += f.size; }
    await flush();
    all = true; done();
  } catch (e) { fail(e); all = true; done(); } finally { note.remove(); }
}

// -- jobs -----------------------------------------------------------------------------------------------
async function start(path, json, then) { const { job: j } = await api(path, { method: 'POST', json }); if (then) S.after.set(j.id, then); track(j); }
const job = (path, json) => start(path, json).catch(fail);
let polling = false;
function track(j) {
  if (j.kind === 'details') return;  // filled in quietly, by itself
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
  if (j.kind === 'setup') {
    const ok = j.state === 'done';
    S.finder = { ...S.finder, ready: ok, job: false, failed: !ok };
    toast(ok ? 'The Z-Library search is ready' : j.error || 'Stopped', { sticky: j.state === 'failed' });
    findChanged();
    return;
  }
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
  if (['import', 'fetch', 'convert', 'addsend', 'get', 'send', 'remove'].includes(j.kind)) reload({ keep: true }).catch(fail);
  if (S.view === 'device' && ['send', 'addsend', 'remove', 'fetch'].includes(j.kind)) { S.filesPicked.clear(); loadDevice().catch(fail); }
}

// What came over from the Kindle: new highlights and the place in each book.
function synced(r, asked) {
  const reader = r.from || 'Kindle';
  const found = [r.highlights && plural(r.highlights, 'new highlight or note', 'new highlights and notes'), r.books && `your place in ${plural(r.books, 'book')}`].filter(Boolean).join(' and ');
  gather('synced', r);
  const copied = r.copied || [], added = copied.length > 0 && `${copied.length === 1 ? copied[0] : plural(copied.length, 'book')} copied from your ${reader}`;
  if (added) toast([added, found && `Also saved: ${found}`].filter(Boolean).join('. '), { list: r.said?.length ? r.said : copied.length > 1 ? copied : [] });
  else if (r.said?.length) toast(found ? `Saved from your ${reader}: ${found}` : `Your ${reader} is up to date`, { list: r.said });
  else if (found) toast(`Saved from your ${reader}: ${found}`); else if (asked) toast(`Your ${reader} is up to date. Nothing new to save.`);
  if (!found && !added && !r.said?.length) return;
  reload({ keep: true }).catch(fail);
  if (S.view === 'highlights') drawHighlights().catch(fail);
}

// -- devices ------------------------------------------------------------------------------------------------
function drawDocks() {
  const box = $('#docks');
  if (!S.devices.length) {
    return box.replaceChildren(h('div', { class: 'nodock' }, unplugged(), h('b', {}, 'Plug in a Kindle or Kobo'), h('small', {}, 'Use its USB cable. It shows up here by itself.')));
  }
  box.replaceChildren(...S.devices.map(d => {
    const el = h('button', { class: `dock${d.problem ? ' problem' : ''}`, 'data-device': d.problem ? null : d.id, title: d.problem ? null : 'Drop books here to send them', 'aria-current': S.view === 'device' && S.device === d.id ? 'true' : null, onclick: () => { $('#side').classList.remove('open'); go('device', d.id); },
      ondragover: e => { if (e.dataTransfer.types.includes('application/x-quire')) { e.preventDefault(); e.stopPropagation(); e.dataTransfer.dropEffect = 'copy'; el.classList.add('over'); } }, ondragleave: () => el.classList.remove('over'),
      ondrop: e => { el.classList.remove('over'); if (!e.dataTransfer.types.includes('application/x-quire')) return; e.preventDefault(); e.stopPropagation(); job(`/api/devices/${d.id}/send`, { ids: [...S.picked] }); } },
    ['kindle', 'kobo'].includes(d.profile) ? slate(d.problem) : icon('files'), h('span', {}, h('b', {}, d.name), d.problem ? h('small', {}, d.problem) : d.free != null && h('small', {}, `${size(d.free)} free`)),
    d.connection !== 'folder' && !d.problem && h('span', { class: 'plugged', role: 'img', 'aria-label': 'Plugged in', title: 'Plugged in' }, icon('plug')));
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
      if (now !== devicesWere) {
        const ids = d => d.map(x => x.id).join();
        const changed = ids(devices) !== ids(S.devices);
        devicesWere = now; S.devices = devices;
        if (!$('.dock.over')) drawDocks();
        const kindle = S.waiting && devices.find(d => d.profile === 'kindle' && !d.problem);
        if (kindle) { const { ids, el } = S.waiting; el.close(); job(`/api/devices/${kindle.id}/send`, { ids }); }
        welcome.changed();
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
  const slow = !content.querySelector('.device-page') && setTimeout(() => { if (S.device === id) content.replaceChildren(h('div', { class: 'empty' }, h('p', {}, `Reading ${d.name}`))); }, 400);
  let books;
  try { ({ books } = await api(`/api/devices/${id}/books`)); } finally { clearTimeout(slow); }
  if (S.device !== id || S.view !== 'device') return;
  S.files = books;
  const kept = new Set(books.map(f => f.id));
  S.filesPicked = new Set([...S.filesPicked].filter(x => kept.has(x)));
  const boxes = [], set = (f, on) => { S.filesPicked[on ? 'add' : 'delete'](f.id); };
  const sync = () => { boxes.forEach(([f, c, r]) => { c.checked = S.filesPicked.has(f.id); r.classList.toggle('on', c.checked); }); drawActions(); };
  const onlyHere = books.filter(f => !f.small && (!f.book || !f.sure));
  drawWhere();
  $('#tools').replaceChildren(...[
    ['kindle', 'kobo'].includes(d.profile) && h('button', { class: 'plain', title: 'Saves highlights, notes and your place in each book, and copies books that are only on it. This also happens whenever you plug it in.', onclick: () => job(`/api/devices/${id}/sync`, {}) }, 'Sync now'),
    d.can_eject && h('button', { class: 'plain', onclick: async () => { try { await api(`/api/devices/${id}/eject`, { method: 'POST', json: {} }); toast(`${mac ? 'Your Mac' : 'Windows'} is ejecting the device. Wait for it to disappear before unplugging.`); } catch (e) { fail(e); } } }, 'Eject'),
    d.connection === 'folder' && h('button', { class: 'plain', onclick: async () => { try { S.devices = (await api(`/api/folders/${id}`, { method: 'DELETE' })).devices; go('library'); } catch (e) { fail(e); } } }, 'Stop using this folder')].filter(Boolean));
  content.replaceChildren(h('div', { class: 'page device-page' }, gather('device', d),
    onlyHere.length > 0 && h('p', { class: 'aside' }, `${plural(onlyHere.length, 'book')} here ${onlyHere.length === 1 ? 'isn\u2019t' : 'aren\u2019t'} in your library.`, h('button', { class: 'link', onclick: () => { S.filesPicked = new Set(onlyHere.map(f => f.id)); sync(); } }, onlyHere.length === 1 ? 'Select it' : 'Select them')),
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
// Books are found in Open Library, and got from Z-Library. Its search program is installed by itself the first time it is needed. A setup that failed waits for the button.
const web = webReads({ S, read: id => read(id), patch: (...a) => patch(...a), tools: (...kids) => $('#tools').replaceChildren(...kids), send: ids => deliver(ids), show: p => openFound(p), common: b => common(b), redraw: () => ideaView(S.view) && ideaDraw(ideaView(S.view)),
  again: () => { web.forget(); if (ideaView(S.view)) ideaDraw(ideaView(S.view)); else reload({ keep: true }).catch(fail); } });
const explore = explorer({ redraw: top => { if (S.view === 'find' && !S.hunt.on) { drawFind(); if (top) content.scrollTop = 0; } }, themes: () => S.facets?.themes || [], speed: () => S.facets?.speed || 250, current: () => S.found, width: () => content.clientWidth - 64, drawn: b => { if (S.found === b) openFound(b).catch(fail); }, tint, deeper, close: () => closeDetail(), show: b => openFound(b).catch(fail),
  finder: () => S.finder || {}, prepare: () => openFind(), setUp: () => setUpFind(), login: () => loginDialog(),
  get: async (f, send, then, cover) => { try { const { job: j } = await api('/api/get', { method: 'POST', json: { key: f.key, cover } }); S.after.set(j.id, ids => { then(ids[0]); if (send) deliver(ids); }); track(j); } catch (e) { fail(e); then(null); } },
  visit: async () => { if (S.view !== 'find' || S.hunt.on) { S.hunt.on = false; go('find'); } else $('#tools .find input')?.blur(); },  // a box somebody is in keeps its own words
  own: async id => { if (S.view === 'find') { S.full = false; await home(); } openDetail(id).catch(fail); },
  hunt: b => { if (S.view === 'find') closeDetail(); else go('find'); S.hunt = { text: [b.title.split(':')[0], b.authors[0]].filter(Boolean).join(' '), results: null, problems: [], busy: false, on: true, want: true }; drawFind(); openFind().catch(fail); } });
// Whatever waits for the search to be ready looks again: the page that searches Z-Library, and a book somebody wants.
const findChanged = () => { if (S.view === 'find' && S.hunt.on) drawFind(); explore.step(); welcome.changed(); };
const welcome = guide({ devices: () => S.devices, finder: () => S.finder ||= {}, themes: () => S.facets?.themes || [], total: () => S.facets?.total || 0, prepare: () => openFind(), gather: books => explore.gather(books), add: () => addDialog(), mail: () => mailDialog(), over: () => { drawDocks(); reload({ keep: true }).catch(fail); } });
async function openFind() {
  S.finder = { ...S.finder, ...await api('/api/find/status') };
  if (!S.finder.ready && !S.finder.job && !S.finder.failed) await setUpFind();
  else findChanged();
}
async function setUpFind() {
  S.finder = { ...S.finder, ready: false, failed: false, job: true };
  try { track((await api('/api/find/setup', { method: 'POST', json: {} })).job); } catch (e) { S.finder.job = false; S.finder.failed = true; fail(e); }
  findChanged();
}
function loginDialog() {
  const saved = S.finder?.saved || '', email = h('input', { type: 'email', value: saved, placeholder: 'you@example.com', autocomplete: 'off', required: true }), password = h('input', { type: 'password', autocomplete: 'off', required: true });
  const keep = async (method, json) => { S.finder = { ...S.finder, ...await api('/api/find/login', { method, json }) }; if (!S.hunt.busy && S.hunt.problems.length) S.hunt.results = null; findChanged(); };
  const el = dialog('Z-Library login', [
    h('p', { class: 'hint' }, 'The email and password you use on Z-Library. You need an account there to search it.'),
    field('Email', email), field('Password', password, `Kept in ${mac ? 'your Mac\u2019s Keychain' : 'Windows Credential Manager'}, not in Quire\u2019s own files.`),
  ], {
    left: saved && h('button', { type: 'button', class: 'danger', onclick: async () => { try { await keep('DELETE'); el.close(); toast('Z-Library login removed'); } catch (e) { fail(e); } } }, 'Remove'),
    onsave: async () => { await keep('PUT', { email: email.value, password: password.value }); toast('Z-Library login saved'); },
  });
  (saved ? password : email).focus();
  return el;
}
function drawFind() {
  const { hunt, finder = {} } = S;
  // What was asked for before it was ready is looked for as soon as it is.
  if (hunt.want && finder.ready && !finder.needs_login) { hunt.want = false; return search(hunt.text); }
  const input = h('input', { type: 'search', value: hunt.on ? hunt.text : explore.S.text, placeholder: hunt.on ? 'Search Z-Library by title or author' : 'Search for any book by title, author or topic', 'aria-label': hunt.on ? 'Title or author' : 'Title, author or topic', autocomplete: 'off', spellcheck: 'false' });
  const get = async (f, then) => { try { const { job: j } = await api('/api/get', { method: 'POST', json: { key: f.key } }); if (then) S.after.set(j.id, then); track(j); } catch (e) { fail(e); } };
  const found = f => h('div', { class: 'found' }, h('div', {}, h('b', {}, f.title), h('p', {}, f.authors.join(', ') || 'Unknown author'), searchRating(f.rating),
    h('small', { class: 'hint' }, [f.format.toUpperCase(), f.language, f.rights].filter(Boolean).join(', '), f.page && /^https?:/.test(f.page) && [' ', h('a', { class: 'about-link', href: f.page, target: '_blank', rel: 'noopener noreferrer' }, 'About this book')])),
  h('div', { class: 'row-of' }, h('button', { onclick: () => get(f) }, 'Get'), h('button', { class: 'primary', onclick: () => get(f, deliver) }, 'Get and send')));
  // The box is only made again for the other search, because somebody may be typing in it.
  const old = $('#tools .find'), kind = `${!!hunt.on} ${!!hunt.on && !!finder.needs_login}`, back = !!(hunt.on || explore.S.text || explore.S.mix || explore.sifted()), able = finder.ready && !finder.needs_login;
  if (old?.dataset.kind === kind) {
    const now = old.querySelector('input'); old.querySelector('.goback').hidden = !back;
    if (document.activeElement !== now) now.value = input.value;
    if (hunt.on) old.querySelector('.primary').disabled = hunt.busy || !able;
  } else {
    if (!hunt.on) input.addEventListener('input', () => explore.typing(input.value));
    input.disabled = !!hunt.on && !!finder.needs_login;
    const leave = () => { closeDetail(); if (!hunt.on) { input.value = ''; return explore.back(); } S.hunt = { ...S.hunt, on: false, want: false }; drawFind(); };
    $('#tools').replaceChildren(h('form', { class: 'find', 'data-kind': kind, onsubmit: e => { e.preventDefault(); closeDetail(); (S.hunt.on ? search : explore.search)(input.value); } }, h('button', { type: 'button', class: 'goback', hidden: !back, onclick: leave }, icon('back'), 'Back'), h('span', { class: 'ask' }, icon('search'), input), h('button', { class: 'primary', disabled: hunt.on && (hunt.busy || !able) }, 'Search'),
      !hunt.on && h('button', { type: 'button', class: 'shuffle', title: 'Show three other kinds of books', onclick: () => { closeDetail(); content.scrollTop = 0; move.flip(() => explore.shuffle()); } }, icon('dice'), 'Shuffle')));
  }
  $('#filter').hidden = !!hunt.on; drawFilters();
  drawWhere();
  if (!hunt.on) return content.replaceChildren(...[explore.view()].flat());
  const empty = (title, text, ...more) => h('div', { class: 'empty' }, h('h2', {}, title), h('p', {}, text), more.some(Boolean) && h('div', { class: 'row-of' }, more));
  const ready = 'Getting the search ready. This happens once and takes a few minutes.';
  const problem = p => [h('p', { class: 'error' }, p.message.startsWith(p.source) ? p.message : `${p.source}: ${p.message}`), h('div', { class: 'row-of' },
    p.setup && h('button', { onclick: () => { hunt.results = null; setUpFind(); } }, 'Set it up again'), /sign in|login/.test(p.message) && h('button', { onclick: loginDialog }, 'Change login'))];
  content.replaceChildren(finder.needs_login ? empty('Search Z-Library', ['Add your Z-Library login to find books and get them straight into your library.', !finder.ready && !finder.failed && ` ${ready}`], h('button', { class: 'primary', onclick: loginDialog }, 'Add login'))
    : finder.failed ? empty('The Z-Library search isn\u2019t set up yet', 'It needs the internet once, and carries on where it stopped.', h('button', { class: 'primary', onclick: setUpFind }, 'Try again'))
      : !finder.ready ? empty('Nearly there', `${ready} You can use the rest of Quire meanwhile.`)
        : hunt.busy ? empty('Searching', `Looking for \u201c${hunt.text}\u201d on Z-Library.`)
          : !hunt.results ? empty('Search Z-Library', 'Search by title or author. What you get goes into your library, and onto your Kindle if you like.')
            : hunt.results.length ? h('div', { class: 'page' }, hunt.problems.map(problem), hunt.results.map(found))
              : hunt.problems.length ? h('div', { class: 'empty' }, h('h2', {}, 'That search didn\u2019t work'), hunt.problems.map(problem))
                : empty('No books found', 'Try another title or author.'));
}
async function search(text) {
  if (!text.trim() || S.hunt.busy || !S.finder?.ready || S.finder.needs_login) return;
  const mine = S.hunt = { text, results: null, problems: [], busy: true, on: true };
  drawFind();
  try { const got = await api(`/api/find?q=${encodeURIComponent(text)}`); Object.assign(mine, got); } catch (e) { fail(e); }
  mine.busy = false; S.hunt.busy = false;
  if (S.view === 'find') drawFind();
}
// -- highlights ----------------------------------------------------------------------------------------------------
// A note stands under the words it was written on. Pressing one opens the book at those words. Selecting some of them to copy doesn't.
const quote = (c, open) => h('div', { class: `quote${c.kind === 'note' ? ' note' : ''}`, ...open && { role: 'button', tabindex: 0, title: 'Open in the book', onclick: () => { if (!String(getSelection())) open(c); },
  onkeydown: e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(c); } } } }, c.text, c.notes?.map(n => h('div', { class: 'said' }, n.text)), h('small', { 'data-clip': c.id }, whereabouts(c)));
const whereabouts = (c, found) => [c.kind === 'note' && 'Note', c.page ? `Page ${c.page}` : found && `${found.about ? 'About page' : 'Page'} ${found.page}`, c.location && c.location[0] !== '~' && `Location ${c.location}`].filter(Boolean).join(', ');
// Most highlights come with only a Kindle location, so their page is worked out from the book and filled in after.
async function fillPages(book, all) {
  if (!book || !all.some(c => c.text && !c.page)) return;
  const pages = await api(`/api/books/${book}/clippings/pages`).catch(() => ({}));
  for (const c of all) if (pages[c.id]) for (const el of document.querySelectorAll(`small[data-clip="${c.id}"]`)) el.textContent = whereabouts(c, pages[c.id]);
}
const placeOf = c => parseInt((c.location || c.page).replace('~', ''), 10) || 0;
const inOrder = all => all.filter(c => c.text && !c.on).sort((x, y) => placeOf(x) - placeOf(y));
async function drawHighlights() {
  const { clippings, books } = await api('/api/clippings');
  if (S.view !== 'highlights') return;
  const file = h('input', { type: 'file', accept: '.txt', hidden: true, onchange: async () => {
    if (!file.files[0]) return;
    const form = new FormData(); form.append('file', file.files[0]);
    try { const r = await api('/api/clippings/import', { method: 'POST', form }); toast(r.added ? `${plural(r.added, 'new highlight')} imported` : 'No new highlights'); S.facets = await api('/api/facets'); drawSections(); drawHighlights().catch(fail); } catch (e) { fail(e); }
  } });
  const choose = h('button', { class: 'plain', title: 'Reads the My Clippings.txt file from a Kindle', onclick: () => file.click() }, 'Import'), known = new Map(books.map(b => [b.id, b]));
  const save = path => h('a', { class: 'button', title: 'Saves them as a Markdown file', href: path, download: 'highlights.md' }, 'Export');
  const groups = Map.groupBy(clippings.filter(c => c.text), c => known.has(c.book) ? String(c.book) : `${c.title}\n${c.author}`);
  $('#tools').replaceChildren(...[choose, groups.size > 0 && save('/api/clippings.md')].filter(Boolean));
  if (!groups.size) return content.replaceChildren(h('div', { class: 'empty' }, h('h2', {}, 'No highlights yet'), h('p', {}, 'Highlight something while you read, here or on your Kindle or Kobo. They show up here by themselves.'), file));
  // A highlight of a book that isn't in the library still gets a cover, drawn from its title.
  const bookOf = g => known.get(g[0].book) || { id: null, title: g[0].title, authors: g[0].author ? [g[0].author] : [], cover: 0 };
  const count = g => { const notes = g.filter(c => c.kind === 'note').length, marks = g.length - notes; return [marks && plural(marks, 'highlight'), notes && plural(notes, 'note')].filter(Boolean).join(', '); };
  const show = key => { S.quotes = key; draw(); content.scrollTop = 0; content.querySelector('button, .card')?.focus({ preventScroll: true }); };
  function draw() {
    const g = groups.get(S.quotes);
    if (g) {
      const b = bookOf(g);
      content.replaceChildren(h('div', { class: 'page' }, h('button', { class: 'link back', onclick: () => show(null) }, 'All highlights'),
        h('header', { class: 'about-book' }, h('div', { class: 'frame', 'data-book': b.id }, coverOf(b)), h('div', {}, h('h2', {}, b.title), h('p', { class: 'hint' }, [b.authors.join(', '), count(g)].filter(Boolean).join('. ')),
          h('div', { class: 'row-of' }, b.id && h('button', { onclick: () => read(b.id) }, 'Read'), b.id && save(`/api/clippings.md?book=${b.id}`), b.id && gather('highlights', b, g)))),
        inOrder(g).map(c => quote(c, b.id && lookUp))));
      return void fillPages(b.id, g);
    }
    S.quotes = null;
    const all = [...groups].sort((x, y) => Math.max(...y[1].map(c => c.id)) - Math.max(...x[1].map(c => c.id)));
    content.replaceChildren(h('div', { class: 'page' }, file, h('div', { class: 'grid' }, all.map(([key, g]) => { const b = bookOf(g); return h('button', { class: 'card', 'data-book': b.id, onclick: () => show(key) }, h('div', { class: 'art' }, h('div', { class: 'frame' }, coverOf(b))), h('h3', { title: b.title }, b.title), h('p', {}, count(g))); }))));
  }
  draw();
}

// -- settings -----------------------------------------------------------------------------------------------------------
async function settingsDialog() {
  let s;
  let found;
  try { [s, found] = await Promise.all([api('/api/settings'), api('/api/find/status')]); } catch (e) { return fail(e); }
  S.finder = { ...S.finder, ...found };
  const line = (title, text, act) => h('div', { class: 'line' }, h('div', {}, h('b', {}, title), text && h('p', { class: 'hint' }, text)), act);
  const go = (label, name, run, stay) => h('button', { type: 'button', 'aria-label': name, onclick: () => { if (!stay) el.close(); run(); } }, label);
  const el = dialog('Settings', [
    h('label', { class: 'line' }, h('div', {}, h('b', {}, 'Reading speed'), h('p', { class: 'hint' }, 'Words you read in a minute. The time each book and chapter takes goes by it. Most people read about 240.')),
      h('input', { type: 'number', class: 'speed', min: 80, max: 800, step: 10, value: s.speed, onchange: async e => { const i = e.currentTarget; try { s.speed = (await api('/api/settings/speed', { method: 'PUT', json: { speed: Number(i.value) } })).speed; await reload({ keep: true }); } catch (x) { i.value = s.speed; fail(x); } } })),
    line('Send to Kindle by email', s.mail ? `To ${s.mail.kindle}` : 'No cable needed.', go(s.mail ? 'Change' : 'Set up', 'Email settings', () => mailDialog())),
    h('label', { class: 'line' }, h('div', {}, h('b', {}, 'Copy books from your Kindle or Kobo'), h('p', { class: 'hint' }, 'When you plug it in, books that are only on it are added to your library. Nothing is sent to it.')),
      h('input', { type: 'checkbox', checked: s.copy, onchange: async e => { const c = e.currentTarget; try { await api('/api/settings/copy', { method: 'PUT', json: { on: c.checked } }); } catch (x) { c.checked = !c.checked; fail(x); } } })),
    line('Z-Library login', found.saved || (found.needs_login ? 'For getting books in Discover.' : 'Set in the .env file.'), go(found.needs_login ? 'Add' : 'Change', 'Z-Library login', loginDialog)),
    line('Folder or memory card', 'Use one as if it were a Kindle or Kobo.', go('Choose', 'Choose a folder or memory card', folderDialog)),
    line('Trash', s.trash.items ? `${plural(s.trash.items, 'item')}, ${size(s.trash.size)}` : 'Empty', s.trash.items > 0 && go('Show', 'Show the trash', trashDialog)),
    line('Library', s.library),
    line('Setup guide', 'Connect an e-reader and Z-Library, and pick a few books.', go('Open', 'Open the setup guide', () => welcome.start())),
    h('h3', {}, 'Extras'), ideas.built.filter(b => partOf(b.key)?.setup).map(b => line(b.label, b.what, go('Change', `Change ${b.label}`, () => partOf(b.key).setup(), true))),
    ideas.later.length > 0 && [h('h3', {}, 'Not ready yet'), ideas.later.map(b => h('div', { class: 'line later', 'aria-disabled': 'true' }, h('div', {}, h('b', {}, b.label), h('p', { class: 'hint' }, b.what))))],
  ], { cancel: 'Close', left: [s.can_quit && h('button', { type: 'button', class: 'plain', onclick: async () => { try { await api('/api/quit', { method: 'POST', json: {} }); document.body.replaceChildren(h('div', { class: 'empty' }, h('h2', {}, 'Quire has closed'), h('p', {}, 'You can close this tab. Start Quire again whenever you like.'))); } catch (e) { fail(e); } } }, 'Quit Quire'), h('span', { class: 'hint' }, `Version ${s.version}`)] });
}
// Opened on the way to sending something, it goes on with that.
const mailDialog = send => mailing(send ? { sent: () => job('/api/email', { ids: send }), back: () => sendWireless(send) } : {});

// -- wiring ----------------------------------------------------------------------------------------------------------------
$('#search input').addEventListener('input', e => { clearTimeout(typing); typing = setTimeout(() => { S.text = e.target.value; S.picked.clear(); if (S.full) closeDetail(); if (S.view !== 'library') { S.filters = []; return go('library'); } drawActions(); drawChips(); reload().catch(fail); }, 180); });
const drawCovers = () => content.style.setProperty('--cover', `${S.cover}px`);
rightClicks({ S, finishing: ids => move.finishing(ids), shuffle: () => { content.scrollTop = 0; move.flip(() => explore.shuffle()); }, web, explore, home, found: openFound, listMenu: (...a) => readings.listMenu(...a), STATUS, COLOURS, addDialog: addHere, bulkEdit, categoryDialog, categoryMenu, deeper, deleteCategory, editDialog, enter, exportDialog, filter, openDetail, patch, read, reload, remove, sendButtons, tagMenu });
S.cover = Math.min(216, Math.max(104, S.cover)); drawCovers();
$('#add').addEventListener('click', addHere);
$('#settings').addEventListener('click', () => settingsDialog());
$('#menu').addEventListener('click', () => $('#side').classList.toggle('open'));
$('#main').addEventListener('click', e => { if (!e.target.closest('#menu')) $('#side').classList.remove('open');
  if ((S.detail || S.found) && !e.target.closest('[data-id], button, a, input, select, textarea, #actions, [popover]')) clearPick();  // beside the details, which closes them
});

addEventListener('keydown', e => {
  if (welcome.open()) return;
  if (readerOpen()) return readerKeys(e);
  if (document.querySelector('dialog[open]')) return;
  const inField = /INPUT|TEXTAREA|SELECT/.test(e.target.tagName) && e.target.type !== 'checkbox';
  if (e.key.toLowerCase() === 'k' && (e.ctrlKey || e.metaKey) && !$('#search').hidden) { e.preventDefault(); $('#side').classList.toggle('open', on('sidesearch')); $('#search input').select(); return; }
  if (e.key === '/' && !inField) { e.preventDefault(); $('#search input').focus(); }
  if (S.full && !inField && (e.key === 'Escape' || (e.altKey && e.key === 'ArrowLeft'))) { e.preventDefault(); if (!document.querySelector(':popover-open')) deeper(false); return; }
  if (S.full && !inField && e.key !== 'Delete') return;  // the books are underneath
  if (e.key === 'Escape') { if (inField) e.target.blur(); else { const inPanel = e.target.closest?.('#detail'); clearPick(); if (inPanel) refocus(); } }
  if (S.view !== 'library' || inField) return;
  if (e.key === 'a' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); pickAll(); }
  if ((e.key === 'Delete' || mac && e.key === 'Backspace') && S.picked.size) remove([...S.picked]); // a Mac's Delete key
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

Object.assign(app, { S, content, reload, go, openDetail, start, track, after: S.after });
drawDocks();
go('library');
pollDevices();
// Somebody with no books yet is new here. Whoever has some has found their way already.
if (!prefs.view.welcomed) api('/api/facets').then(f => { if (!f.total) return welcome.start(); prefs.view.welcomed = true; savePrefs(); }).catch(() => {});
api('/api/jobs').then(({ jobs }) => jobs.filter(j => ['waiting', 'running'].includes(j.state)).forEach(track)).catch(() => {});
