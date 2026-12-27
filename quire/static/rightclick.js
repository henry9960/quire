// The menus a right click opens: on a book, on several, on a folder, and on the empty page.
import { addIcon } from './ideas.js';
import { api, coverOf, fail, h, icon, plural, toast } from './ui.js';

addIcon('trash', '<path d="M4 7h16M9 7V4.500h6V7M6.500 7l1 12.500h9l1-12.500M10 11v5M14 11v5"/>');
addIcon('copy', '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>');
addIcon('dice', '<rect x="4" y="4" width="16" height="16" rx="3.500"/><path d="M8.800 8.800h.01M15.200 8.800h.01M12 12h.01M8.800 15.200h.01M15.200 15.200h.01" stroke-width="2.600"/>');
addIcon('person', '<circle cx="12" cy="8" r="3.800"/><path d="M4.500 20c.8-4 3.800-6 7.500-6s6.700 2 7.500 6"/>');
addIcon('note', '<path d="M5 4h14v11l-5 5H5zM14 20v-5h5M8.500 9h7M8.500 12.500h4"/>');

let shut = null;
// kids get a function that closes the menu. It isn't one that closes by itself: on a Mac it would, as the button comes up.
function open(e, held, kids) {
  shut?.();
  const over = new AbortController(), was = document.activeElement;
  const close = () => { if (shut !== close) return; shut = null; box.unfold?.(); over.abort(); held?.classList.remove('held'); box.classList.add('going'); setTimeout(() => box.remove(), 120); };
  const buttons = () => [...box.querySelectorAll('button:not(:disabled)')].filter(b => !b.closest('.shelve'));
  const box = h('div', { class: 'menu rightclick', popover: 'manual', role: 'menu', tabindex: -1, onkeydown: k => {
    k.stopPropagation();
    if (k.key === 'Escape' || k.key === 'Tab') { k.preventDefault(); close(); was?.focus?.({ preventScroll: true }); }
    const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[k.key], all = buttons();
    if (step) { k.preventDefault(); const i = all.indexOf(document.activeElement); all[i < 0 ? (step > 0 ? 0 : all.length - 1) : (i + step + all.length) % all.length].focus(); }
  }, oncontextmenu: k => k.preventDefault(), onpointerover: p => {  // another row puts away what one has opened, unless somebody is typing in it
    const at = p.target.closest('button, .shelve'); clearTimeout(box.leaving);
    if (at && !at.closest('.shelve') && !at.matches('.further') && !box.querySelector('.shelve input:focus:not([type=checkbox], :placeholder-shown)')) box.leaving = setTimeout(() => box.unfold?.(), 180);
  } }, kids(close));
  document.body.append(box);
  box.showPopover();
  shut = close;
  held?.classList.add('held');
  const width = box.offsetWidth, height = box.offsetHeight, right = e.clientX + width > innerWidth - 8, up = e.clientY + height > innerHeight - 8;
  box.style.left = `${Math.max(8, right ? e.clientX - width : e.clientX)}px`; box.style.top = `${up ? Math.max(8, innerHeight - height - 8) : e.clientY}px`;
  box.style.transformOrigin = `${right ? '100%' : '0'} ${up ? `${Math.min(height, e.clientY - Math.max(8, innerHeight - height - 8))}px` : '0'}`;
  box.focus({ preventScroll: true, focusVisible: false });
  const signal = over.signal;
  addEventListener('pointerdown', p => { if (!box.contains(p.target)) close(); }, { capture: true, signal });
  addEventListener('wheel', p => { if (!box.contains(p.target)) close(); }, { passive: true, signal });
  for (const type of ['blur', 'resize']) addEventListener(type, close, { signal });
}

const line = () => h('hr', {});
// A row with more behind it. It opens at the right of the menu, which stays, by pointing at it, pressing it, or with the right arrow. fill() gets the place to put it in.
function further(pic, label, fill) {
  let side = null, timer;
  const row = h('button', { role: 'menuitem', class: 'further', 'aria-haspopup': 'true', 'aria-expanded': 'false', onclick: () => unfold(), onpointerenter: () => { clearTimeout(timer); timer = setTimeout(unfold, 110); }, onpointerleave: () => clearTimeout(timer),
    onkeydown: k => { if (k.key !== 'ArrowRight') return; k.preventDefault(); k.stopPropagation(); unfold(); side?.querySelector('input, button')?.focus({ preventScroll: true }); } }, icon(pic), h('span', {}, label), icon('next'));
  const fold = () => { clearTimeout(timer); side?.remove(); side = null; row.setAttribute('aria-expanded', 'false'); };
  function unfold() {
    const box = row.closest('.rightclick');
    if (side || !box || box.classList.contains('going')) return;
    box.unfold?.(); box.unfold = fold;
    fill({ closest: () => null, hold: (name, kids) => { side = h('div', { class: 'menu shelve', popover: 'manual', role: 'group', 'aria-label': name, onkeydown: keys }, kids); } });
    if (!side) return;
    row.after(side);
    side.showPopover(); row.setAttribute('aria-expanded', 'true');
    const at = box.getBoundingClientRect(), from = row.getBoundingClientRect(), { offsetWidth: width, offsetHeight: height } = side, left = at.right + 4 + width > innerWidth - 8;
    side.style.left = `${left ? Math.max(8, at.left - width - 4) : at.right + 4}px`; side.style.top = `${Math.max(8, Math.min(from.top - 6, innerHeight - height - 8))}px`;
    side.style.transformOrigin = left ? '100% 20px' : '0 20px';
  }
  function keys(k) {
    k.stopPropagation();
    const words = k.target.matches('input:not([type=checkbox])'), all = [...side.querySelectorAll('input, button')], step = { ArrowDown: 1, ArrowUp: -1 }[k.key];
    if (k.key === 'Escape' || k.key === 'ArrowLeft' && !(words && k.target.value)) { k.preventDefault(); fold(); row.focus(); }
    if (step) { k.preventDefault(); all[(all.indexOf(k.target) + step + all.length) % all.length].focus(); }
  }
  return row;
}
// q is what app.js lends.
export function rightClicks(q) {
  const { S } = q; q.show = b => q.found(b);
  const statuses = (now, pick) => h('div', { class: 'choose', role: 'group', 'aria-label': 'Reading status' }, Object.entries(q.STATUS).map(([v, t]) => h('button', { 'aria-pressed': String(v === now), onclick: () => pick(v) }, t)));
  const row = close => (pic, label, run, kind) => !run ? h('p', { class: 'fact-of-it' }, icon(pic), h('span', {}, label)) : h('button', { role: 'menuitem', class: kind, onclick: () => { close(); run(); } }, icon(pic), h('span', {}, label));
  // An author's other books: those in the library if there are any, and everything they wrote, in Discover.
  const moreBy = (item, by, besides) => {
    const mine = S.facets?.authors.find(a => a.name.toLowerCase() === by.toLowerCase()), all = () => q.explore.by(by);
    if (!((mine?.count || 0) > besides)) return item('person', `More by ${by}`, all);
    const here = item('books', 'In your library', () => q.filter('author', mine.name));
    here.append(h('small', {}, String(mine.count)));
    return further('person', `More by ${by}`, at => at.hold(`Books by ${by}`, [here, item('search', 'All books in Discover', all)]));
  };
  const sending = (ids, books) => { const [first] = q.sendButtons(ids, books); return first.matches('button') ? ['send', first.textContent, () => first.click()] : ['check', first.textContent, null]; };
  // A book from the library shows there, also when it was found in Discover.
  const show = async id => { if (!['library', 'reading'].includes(S.view)) await q.home(); return q.openDetail(id); };
  // A book nobody has finished yet, out of the whole library or one folder.
  async function surprise(search) {
    try {
      const { books } = await api(`/api/books?${new URLSearchParams({ q: search, limit: 500 })}`), fresh = books.filter(b => b.status === 'want'), some = fresh.length ? fresh : books.filter(b => b.status !== 'read');
      if (!some.length) return toast('You have finished every book here');
      const b = some[Math.floor(Math.random() * some.length)];
      await show(b.id); toast(`How about ${b.title}?`);
    } catch (e) { fail(e); }
  }
  async function copy(b) { try { await navigator.clipboard.writeText([b.title, b.authors.join(', ')].filter(Boolean).join(' by ')); toast('Copied'); } catch { fail(new Error('Copying didn\u2019t work.')); } }
  async function note(id) { 
    try {
      await show(id);
      const box = document.querySelector('#detail .notes textarea');
      box?.scrollIntoView({ block: 'center' }); box?.focus({ preventScroll: true });
    } catch (e) { fail(e); }
  }

  const book = (e, b, held) => open(e, held, close => {
    const item = row(close), locked = b.formats.length && b.formats.every(f => f.drm), sends = sending([b.id], [b]);
    let stars = b.rating;
    const rate = h('div', { class: 'stars', role: 'group', 'aria-label': 'Rating' }, [1, 2, 3, 4, 5].map(n => h('button', { 'aria-label': plural(n, 'star'), 'aria-pressed': String(stars >= n), onclick: () => {
      stars = stars === n ? 0 : n; [...rate.children].forEach((s, i) => s.setAttribute('aria-pressed', String(stars > i))); q.patch(b.id, { rating: stars }); } }, icon('star'))));
    return [h('div', { class: 'about-it' }, h('span', { class: 'small' }, coverOf(b)), h('div', {}, h('b', {}, b.title), h('small', {}, b.authors.join(', ') || 'Unknown author'), rate)),
      statuses(b.status, v => { close(); q.patch(b.id, { status: v }); }), line(),
      !locked && item('reader', b.place?.percent > 0 && b.status !== 'read' ? 'Continue reading' : 'Read', () => q.read(b.id)),
      item('books', 'Open its page', () => show(b.id).then(() => q.deeper(true)).catch(fail)), item(...sends), line(),
      further('files', 'Put in a category', at => q.categoryMenu(at, [b.id], b.categories, b.tags)), further('list', 'Add to a list', at => q.listMenu(at, [b.id], b.lists)), further('tag', 'Change tags', at => q.tagMenu(at, b)), item('note', 'Write a note', () => note(b.id)), line(),
      b.authors[0] && moreBy(item, b.authors[0], 1), b.series && item('books', `More in ${b.series}`, () => q.filter('series', b.series)),
      item('copy', 'Copy title and author', () => copy(b)), item('folder', 'Show the file', () => api(`/api/books/${b.id}/reveal`, { method: 'POST', json: {} }).catch(fail)), line(),
      item('pencil', 'Edit details', () => q.editDialog(b)), item('trash', 'Delete', () => q.remove([b.id]), 'danger')].filter(Boolean);
  });
  // A book in Discover that isn't in the library yet. The same menu, with what can be done with it.
  const other = (e, b, held) => open(e, held, close => {
    const item = row(close), by = b.authors[0], kind = b.themes[0];
    return [h('div', { class: 'about-it' }, h('span', { class: 'small' }, q.explore.cover(b)), h('div', {}, h('b', {}, b.title), h('small', {}, b.authors.join(', ') || 'Unknown author'), q.explore.stars(b))), line(),
      item('books', 'Open its page', () => q.show(b).then(() => q.deeper(true))), item('plus', 'Get this book', () => q.explore.want(b)), line(),
      by && moreBy(item, by, 0), kind && item('tag', `More in ${kind}`, () => q.explore.only(kind)),
      item('copy', 'Copy title and author', () => copy(b)), item('open', 'Read reviews on Goodreads', () => h('a', { href: q.explore.goodreads(b), target: '_blank', rel: 'noopener noreferrer' }).click())].filter(Boolean);
  });
  const discover = e => open(e, null, close => {
    const item = row(close), at = q.explore.S;
    return [item('dice', 'Shuffle', () => q.shuffle()), (at.mix || at.results || at.text) && item('star', 'Recommended for you', () => q.explore.search('')), line(), item('plus', 'Add books', q.addDialog)].filter(Boolean);
  });
  const several = (e, ids) => open(e, null, close => {
    const item = row(close), sends = sending(ids);
    return [h('div', { class: 'about-it' }, h('b', {}, `${ids.length} books`)),
      statuses(null, async v => { close(); const then = v === 'read' ? q.finishing(ids) : () => {}; try { await api('/api/books/bulk', { method: 'POST', json: { ids, changes: { status: v } } }); await q.reload({ keep: true }); then(); } catch (x) { fail(x); } }), line(),
      item(...sends), further('files', 'Put in a category', at => q.categoryMenu(at, ids)), further('list', 'Add to a list', at => q.listMenu(at, ids)), item('pencil', 'Edit details', () => q.bulkEdit(ids)), item('copy', 'Save copies', () => q.exportDialog(ids)), line(),
      item('trash', `Delete ${ids.length} books`, () => q.remove(ids), 'danger')];
  });
  const folder = (e, c, held) => open(e, held, close => {
    const item = row(close), paint = async k => { close(); try { await api(`/api/categories/${c.id}`, { method: 'PUT', json: { name: c.name, colour: k, parent: c.parent } }); await q.reload({ keep: true }); } catch (x) { fail(x); } };
    return [h('div', { class: 'about-it' }, h('div', {}, h('b', {}, c.name), h('small', {}, plural(c.count, 'book')))),
      h('div', { class: 'dots', role: 'group', 'aria-label': 'Colour' }, q.COLOURS.map(k => h('button', { class: k, 'aria-label': k, title: k, 'aria-pressed': String(k === c.colour), onclick: () => paint(k) }))), line(),
      item('open', 'Open', () => q.enter(c)), c.count > 0 && item('dice', 'Pick a book for me', () => surprise(`category:"${c.id}"`)), item('plus', 'New category inside', () => q.categoryDialog(null, null, c.id)), line(),
      item('pencil', 'Rename or edit', () => q.categoryDialog(c)), item('trash', 'Delete category', () => q.deleteCategory(c), 'danger')].filter(Boolean);
  });
  const page = e => open(e, null, close => {
    const item = row(close);
    return [item('plus', 'Add books', q.addDialog), item('files', 'New category', () => q.categoryDialog()), S.facets?.total > 0 && item('dice', 'Pick a book for me', () => surprise(''))].filter(Boolean);
  });

  document.addEventListener('contextmenu', async e => {
    const on = s => e.target.closest?.(s);
    if (on('input, textarea, select, dialog, #reader, .rightclick, a[href]') || String(getSelection())) return;
    const post = on('[data-post]'), site = on('[data-site]');
    if (site) { e.preventDefault(); return open(e, site, close => q.web.siteMenu(site, row(close), line)); }
    if (post) { e.preventDefault(); return open(e, post, close => q.web.postMenu(post, row(close), line)); }
    const f = on('[data-category]'), row_ = on('#content [data-id], #content [data-book]'), found = q.explore.bookAt(e.target), front = on('#detail .front');
    if (f) { const c = S.facets?.categories.find(x => x.id === +f.dataset.category); if (c) { e.preventDefault(); folder(e, c, f); } return; }
    if (found?.b && !found.b.owned) { e.preventDefault(); return other(e, found.b, found.el); }
    if (row_ || found?.b || front) {
      const id = found?.b ? found.b.owned : row_ ? +(row_.dataset.id || row_.dataset.book) : S.detail;
      if (!id) return;
      e.preventDefault();
      if (row_ && S.picked.size > 1 && S.picked.has(id)) return several(e, [...S.picked]);
      try { book(e, await api(`/api/books/${id}`), row_ || found?.el); } catch (x) { fail(x); }
      return;
    }
    if (on('#content') && ['library', 'reading'].includes(S.view)) { e.preventDefault(); page(e); }
    if (on('#content') && S.view === 'find' && !S.hunt.on) { e.preventDefault(); discover(e); }
  });
}
