import { api, coverOf, fail, h, icon, plural } from '../ui.js';
import { addIcon, app, idea } from '../ideas.js';

addIcon('walkin-up', '<path d="M6 14l6-6 6 6"/>');
addIcon('walkin-down', '<path d="M6 10l6 6 6-6"/>');
addIcon('walkin-left', '<path d="M14 6l-6 6 6 6"/>');
addIcon('walkin-right', '<path d="M10 6l6 6-6 6"/>');
const content = document.querySelector('#content');
const ROOM = 60, KIND = 'application/x-quire-shelf';
let at, room = ROOM, last = null, dragged = null;

// The category on screen: null for All books, undefined where the usual grid is better.
function where() {
  const { text, filters, facets } = app.S, all = facets?.categories || [];
  if (text || !all.length || filters.length > 1) return undefined;
  if (!filters.length) return null;
  const c = filters[0].field === 'category' && app.category(filters[0].value);
  return c && all.some(x => x.parent === c.id) ? c.id : undefined;
}

async function load(box) {
  const mine = at, { sort, desc } = app.S;
  const data = await api(`/api/ideas/walkin/shelves?${new URLSearchParams({ sort, desc: desc ? 1 : 0, room, ...(mine !== null && { category: mine }) })}`);
  if (!box.isConnected || mine !== at) return;
  const text = JSON.stringify(data);
  if (last?.at === mine && last.text === text && box.firstChild) return;
  last = { at: mine, text, data };
  // Drawn again in place: the page keeps its scroll and the keyboard keeps its spot.
  const top = content.scrollTop, had = box.contains(document.activeElement) && document.activeElement, spot = had && (had.dataset.id ? `[data-id="${had.dataset.id}"]` : had.dataset.spot && `[data-spot="${had.dataset.spot}"]`);
  fill(box, data);
  app.marks();
  const cards = [...box.querySelectorAll('[data-id]')];
  for (const c of cards) c.tabIndex = -1;
  const first = cards.find(c => +c.dataset.id === app.S.at) || cards[0];
  if (first) first.tabIndex = 0;
  content.scrollTop = top;
  let to = spot ? box.querySelector(spot) : null;
  if (to?.disabled) to = to.parentElement.querySelector('button:not(:disabled)'); // it reached the end of the row
  to?.focus({ preventScroll: true });
}

function fill(box, { shelves, books }) {
  const known = new Map(books.map(b => [b.id, b])), tops = shelves.filter(s => s.id !== null);
  box.replaceChildren(...shelves.map(s => {
    const cards = s.books.map(id => known.get(id)).filter(Boolean).map(app.card);
    const more = s.total > s.books.length && (at === null && s.id !== null
      ? h('button', { class: 'link', onclick: () => app.filter('category', String(s.id)) }, `See all ${plural(s.total, 'book')} in ${s.name}`)
      : h('button', { 'data-spot': 'more', onclick: () => { room += 120; load(box).catch(fail); } }, `Show more of ${plural(s.total, 'book')}`));
    return h('section', { class: 'walkin-shelf', 'aria-label': s.name }, at === null && head(box, s, tops),
      s.folders.length || cards.length ? h('div', { class: 'grid' }, s.folders.map(f => folder(box, f, s.folders, known)),
        cards.length > 0 && h('div', { class: 'walkin-books', role: 'listbox', 'aria-label': `Books in ${s.name}`, 'aria-multiselectable': 'true' }, cards))
        : h('p', { class: 'hint' }, 'Nothing here yet. Drag books onto the name, or open it and paste a link to an article.'),
      more && h('p', { class: 'walkin-more' }, more));
  }));
}

function head(box, s, tops) {
  if (s.id === null) return h('header', { class: 'walkin-head walkin-loose' }, h('h3', {}, s.name), h('span', { class: 'hint' }, plural(s.total, 'book')));
  return moves(box, app.takesBooks(h('header', { class: `walkin-head ${s.colour}` }, h('h3', {}, h('button', { class: 'plain', onclick: () => app.filter('category', String(s.id)) }, icon('folder'), s.name)),
    h('span', { class: 'hint' }, plural(s.count, 'book')), arrows(box, s, tops, 'up', 'down')), () => app.shelve(s, [...app.S.picked])), s, tops);
}

function folder(box, f, all, known) {
  const covers = f.covers.map(id => known.get(id)).filter(Boolean).map(b => h('span', {}, coverOf(b)));
  return moves(box, app.takesBooks(h('div', { class: `walkin-folder ${f.colour}` },
    h('button', { class: 'walkin-open', 'aria-label': `${f.name}, ${plural(f.count, 'book')}`, onclick: () => app.filter('category', String(f.id)) },
      h('span', { class: 'walkin-peep', 'aria-hidden': 'true' }, covers, h('i')), h('b', {}, f.name), h('span', { class: 'hint' }, plural(f.count, 'book'))),
    arrows(box, f, all, 'left', 'right')), () => app.shelve(f, [...app.S.picked])), f, all);
}

// -- the person's own order --------------------------------------------------------------
async function place(box, c, all, to) {
  const ids = all.map(x => x.id).filter(id => id !== c.id);
  ids.splice(to, 0, c.id);
  try { await api('/api/ideas/walkin/order', { method: 'PUT', json: { ids } }); await load(box); } catch (e) { fail(e); }
}
function arrows(box, c, all, back, on) {
  const i = all.findIndex(x => x.id === c.id), spot = `, ${i + 1} of ${all.length}`;
  if (all.length < 2) return null;
  return h('span', { class: 'walkin-moves' },
    h('button', { class: 'icon', 'data-spot': `${c.id}-back`, disabled: i === 0, title: 'Move earlier', 'aria-label': `Move ${c.name} earlier${spot}`, onclick: () => place(box, c, all, i - 1) }, icon(`walkin-${back}`)),
    h('button', { class: 'icon', 'data-spot': `${c.id}-on`, disabled: i === all.length - 1, title: 'Move later', 'aria-label': `Move ${c.name} later${spot}`, onclick: () => place(box, c, all, i + 1) }, icon(`walkin-${on}`)));
}
// The same by dragging, onto another category that shares the shelf.
function moves(box, el, c, all) {
  const fits = e => e.dataTransfer.types.includes(KIND) && dragged !== c.id && all.some(x => x.id === dragged);
  if (all.length > 1) el.draggable = true;
  el.addEventListener('dragstart', e => { dragged = c.id; e.dataTransfer.setData(KIND, String(c.id)); e.dataTransfer.effectAllowed = 'move'; });
  el.addEventListener('dragend', () => { dragged = null; });
  el.addEventListener('dragover', e => { if (fits(e)) { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; el.classList.add('over'); } });
  el.addEventListener('dragleave', () => el.classList.remove('over'));
  el.addEventListener('drop', e => { el.classList.remove('over'); if (fits(e)) { e.preventDefault(); place(box, all.find(x => x.id === dragged), all, all.findIndex(x => x.id === c.id)); } });
  return el;
}

// -- choosing several books, and the arrow keys ----------------------------------------------
// The usual ways count along one long list. Here a range is what lies between two books on screen, and a book can be there twice.
function range(e, box) {
  const { S } = app, cards = [...box.querySelectorAll('[data-id]')], z = cards.indexOf(e.target.closest('[data-id]'));
  if (!e.shiftKey || e.ctrlKey || e.metaKey || !S.anchor || z < 0) return;
  const a = cards.reduce((best, c, i) => +c.dataset.id === S.anchor && (best < 0 || Math.abs(i - z) < Math.abs(best - z)) ? i : best, -1);
  if (a < 0) return;
  e.stopPropagation();
  for (const c of cards.slice(Math.min(a, z), Math.max(a, z) + 1)) S.picked.add(+c.dataset.id);
  app.closeDetail();
  app.marks();
}
function upDown(e, box) {
  const here = e.target.closest('[data-id]');
  if (!here || (e.key !== 'ArrowUp' && e.key !== 'ArrowDown')) return;
  e.preventDefault(); e.stopPropagation();
  const from = here.getBoundingClientRect(), way = e.key === 'ArrowDown' ? 1 : -1;
  const spots = [...box.querySelectorAll('[data-id]')].map(el => { const r = el.getBoundingClientRect(); return { el, down: (r.top - from.top) * way, side: Math.abs(r.left - from.left) }; }).filter(s => s.down > 40);
  const row = Math.min(...spots.map(s => s.down)), to = spots.filter(s => s.down < row + 40).sort((a, b) => a.side - b.side)[0]?.el;
  to?.focus();
  to?.scrollIntoView({ block: 'nearest' });
}

idea('walkin', {
  library() {
    const now = where();
    if (now === undefined) { at = undefined; return null; }
    if (now !== at) { at = now; room = ROOM; }
    // Marked as whole, so that scrolling doesn't fetch the plain list too.
    const box = h('div', { class: 'walkin', 'data-whole': '' });
    box.addEventListener('click', e => range(e, box), true);
    box.addEventListener('keydown', e => upDown(e, box));
    if (last?.at === at) fill(box, last.data);
    load(box).catch(fail);
    return box;
  },
});
