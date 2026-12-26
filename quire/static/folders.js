// The folders categories are drawn as: a back, the newest books standing in it, and a front that tilts open.
import { on } from './ideas.js';
import { coverOf, h, plural } from './ui.js';

const NS = 'http://www.w3.org/2000/svg';
const BACK = 'M1 13A12 12 0 0 1 13 1H57C69 1 70 19 83 19H163A12 12 0 0 1 175 31V108H1Z';
const FRONT = 'M0 20A12 12 0 0 1 12 8H56C70 8 73 0 88 0H164A12 12 0 0 1 176 12V77A13 13 0 0 1 163 90H13A13 13 0 0 1 0 77Z';
function drawing(box, ...paths) {
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', box);
  svg.setAttribute('aria-hidden', 'true');
  for (const [d, name] of paths) { const p = document.createElementNS(NS, 'path'); p.setAttribute('d', d); p.setAttribute('class', name); svg.append(p); }
  return svg;
}
const ZIP = 'M0 16A14 14 0 0 1 14 2H162A14 14 0 0 1 176 16V87A13 13 0 0 1 163 100H13A13 13 0 0 1 0 87Z', TEETH = Array.from({ length: 13 }, (_, i) => `M17 ${22 + i * 5.600}h6`).join('');
// A blank page with a turned corner, for a folder with fewer books than places.
const paper = () => drawing('0 0 64 84', ['M7 0H46L64 18V77A7 7 0 0 1 57 84H7A7 7 0 0 1 0 77V7A7 7 0 0 1 7 0Z', 'leaf'], ['M46 0L64 18H51A5 5 0 0 1 46 13Z', 'corner'],
  ['M10 20H36', 'line strong'], ['M10 29H52M10 37H34M40 37H50', 'line']);

const ago = when => {
  const m = (Date.now() - new Date(when)) / 60000;
  return m < 60 ? 'now' : m < 1440 ? `${Math.floor(m / 60)}h` : m < 43200 ? `${Math.floor(m / 1440)}d` : m < 525600 ? `${Math.floor(m / 43200)}mo` : `${Math.floor(m / 525600)}y`;
};
const initial = name => [...name.trim()][0]?.toUpperCase() || '';

// The folder on its own, for a place to drop things.
export const folderArt = colour => h('div', { class: `tile ${colour}` }, h('span', { class: 'folder3d', 'aria-hidden': 'true' }, drawing('0 0 176 108', [BACK, 'back']), h('span', { class: 'sheets of2' }, h('span', { class: 'sheet' }, paper()), h('span', { class: 'sheet' }, paper())),
  h('span', { class: 'front' }, h('span', { class: 'glass' }), drawing('0 0 176 90', [FRONT, 'rim'], ['M22 72H154M22 79H154', 'creases']))));
// Every book in it is finished, so it is zipped shut.
const zipped = c => h('span', { class: 'folder3d', 'aria-hidden': 'true' }, drawing('0 0 176 108', [BACK, 'back']),
  h('span', { class: 'front' }, drawing('0 0 176 100', [ZIP, 'shell'], ['M15 18V94M25 18V94', 'rails'], [TEETH, 'teeth']), h('span', { class: 'pull' }), h('span', { class: 'when' }, `Read \u00b7 ${plural(c.count, 'book')}`)));
// These covers are small and few, so they are there from the start instead of one by one.
const now = b => { const el = coverOf(b); if (el.tagName === 'IMG') el.loading = 'eager'; return el; };
// Its favourite, held by a paperclip.
const stamp = b => h('span', { class: 'stamp' }, h('span', { 'data-book': b.id }, now(b)), drawing('0 0 14 34', ['M4 12V26a3.500 3.500 0 0 0 7 0V7a5 5 0 0 0-10 0V25', 'clip']));

// c is a category as /api/facets gives it, with the names of its tags. `more` goes in the corner of the tile.
export function folderTile(c, { tags = [], inside = 0, open, more }) {
  const shut = on('zipped') && c.count > 0 && c.read === c.count, best = !shut && on('clipped') && c.best;
  const books = c.books.filter(b => b.id !== best?.id);  // the one on the front isn't inside too
  const sheets = [...books.map(b => h('span', { class: 'sheet book', 'data-book': b.id }, now(b))), ...Array.from({ length: Math.max(0, 2 - books.length) }, () => h('span', { class: 'sheet' }, paper()))];
  const facts = [plural(c.count, 'book'), inside && plural(inside, 'folder'), tags.length && plural(tags.length, 'tag')].filter(Boolean);
  return h('div', { class: `tile ${c.colour}${shut ? ' zip' : ''}${best ? ' best' : ''}`, 'data-category': c.id },
    h('button', { class: 'tile-open', 'aria-label': [c.name, ...facts].join(', '), onclick: open },
      shut ? zipped(c) : h('span', { class: 'folder3d', 'aria-hidden': 'true' }, drawing('0 0 176 108', [BACK, 'back']), h('span', { class: `sheets of${sheets.length}` }, sheets),
        h('span', { class: 'front' }, h('span', { class: 'glass' }), drawing('0 0 176 90', [FRONT, 'rim'], ['M22 72H154M22 79H154', 'creases']),
          c.by.length ? h('span', { class: 'people' }, c.by.map(n => h('i', {}, initial(n)))) : h('span', { class: 'letter' }, initial(c.name)),
          best ? stamp(best) : c.latest && h('span', { class: 'when' }, `Added ${ago(c.latest)}`))),
      h('b', {}, c.name), h('span', { class: 'facts' }, facts.join(' \u00b7 '))), more);
}

export const newFolderTile = open => h('div', { class: 'tile fresh' }, h('button', { class: 'tile-open', onclick: open },
  h('span', { class: 'folder3d', 'aria-hidden': 'true' }, drawing('0 0 176 130', ['M1 13A12 12 0 0 1 13 1H57C69 1 70 19 83 19H163A12 12 0 0 1 175 31V117A12 12 0 0 1 163 129H13A12 12 0 0 1 1 117Z', 'dashes'], ['M88 62V92M73 77H103', 'plus'])),
  h('b', {}, 'New category'), h('span', { class: 'facts' }, 'Group your books and tags')));

// Folders in a single row. What doesn't fit runs off to the side, and the row is pulled along with the mouse, or swiped.
const still = matchMedia('(prefers-reduced-motion: reduce)');
const places = new Map();  // how far each row was pulled, for when it is drawn again
export function folderRow(key, tiles) {
  const row = h('div', { class: 'tiles' }, tiles);
  const edges = () => { row.classList.toggle('before', row.scrollLeft > 1); row.classList.toggle('after', row.scrollLeft < row.scrollWidth - row.clientWidth - 1); };
  // When there are more than fit, the last one in sight is cut off part-way, so that it's plain the row goes on.
  const fit = () => {
    const css = getComputedStyle(row), usual = parseFloat(css.getPropertyValue('--usual')), gap = parseFloat(css.columnGap), room = row.clientWidth - parseFloat(css.paddingLeft);
    const seen = room / (usual + gap), whole = Math.floor(seen), part = Math.min(.75, Math.max(.3, seen - whole));
    row.style.setProperty('--wide', row.childElementCount * (usual + gap) - gap > room && whole ? `${(room - whole * gap) / (whole + part)}px` : `${usual}px`);
    edges();
  };
  let speed = 0, gliding = 0;
  const glide = () => { speed *= .94; row.scrollLeft -= speed; gliding = Math.abs(speed) > .5 ? requestAnimationFrame(glide) : 0; };
  row.addEventListener('scroll', () => { places.set(key, row.scrollLeft); edges(); }, { passive: true });
  row.addEventListener('dragstart', e => e.preventDefault());  // the browser would pick up a cover instead
  row.addEventListener('pointerdown', e => {
    cancelAnimationFrame(gliding);
    if (e.button || e.pointerType !== 'mouse' || row.scrollWidth <= row.clientWidth) return;
    const { clientX: start, pointerId } = e, from = row.scrollLeft, over = new AbortController();
    let last = start, at = e.timeStamp, pulled = false;
    speed = 0;
    addEventListener('pointermove', m => {
      if (m.pointerId !== pointerId || (!pulled && Math.abs(m.clientX - start) < 6)) return;
      if (!pulled) { pulled = true; row.setPointerCapture(pointerId); row.classList.add('held'); }
      speed = (m.clientX - last) / Math.max(1, m.timeStamp - at) * 16; last = m.clientX; at = m.timeStamp;
      row.scrollLeft = from - (m.clientX - start);
    }, { signal: over.signal });
    const end = u => {
      if (u.pointerId !== pointerId) return;
      over.abort();
      if (!pulled) return;
      row.classList.remove('held');
      // Letting go isn't a click on the folder under the mouse.
      const stop = c => { c.preventDefault(); c.stopPropagation(); };
      row.addEventListener('click', stop, { capture: true, once: true });
      setTimeout(() => row.removeEventListener('click', stop, { capture: true }));
      if (!still.matches && u.timeStamp - at < 60) glide();
    };
    for (const type of ['pointerup', 'pointercancel']) addEventListener(type, end, { signal: over.signal });
  });
  queueMicrotask(() => { if (!row.isConnected) return; fit(); row.scrollLeft = places.get(key) || 0; edges(); });  // once it is on the page
  new ResizeObserver(fit).observe(row);
  return row;
}

// Runs `change`, and lets the books in a folder fly from it to their places on the page, or back again.
let flying = null;
const onScreen = r => r.top < innerHeight && r.left < innerWidth && r.right > 0;
export async function travel(category, books, change) {
  if (!document.startViewTransition || still.matches || document.hidden) return change();
  flying?.skipTransition();
  const named = [];
  const name = ids => {
    for (const el of named.splice(0)) el.style.viewTransitionName = '';
    const tile = document.querySelector(`#content .tile[data-category="${category}"]`);
    const pairs = tile ? [...tile.querySelectorAll('[data-book]')].map(el => [+el.dataset.book, el]) : (ids || []).map(id => [id, document.querySelector(`#content .card[data-id="${id}"] .frame`)]);
    for (const [id, el] of pairs) if (el && onScreen(el.getBoundingClientRect())) { el.style.viewTransitionName = `book-${id}`; named.push(el); }
    return pairs.map(p => p[0]);
  };
  const ids = name(books);
  const now = flying = document.startViewTransition(async () => { await change(); name(ids); });
  now.ready.catch(() => {});
  try { await now.updateCallbackDone; } finally { now.finished.catch(() => {}).finally(() => { if (flying === now) flying = null; for (const el of named) el.style.viewTransitionName = ''; }); }
}
