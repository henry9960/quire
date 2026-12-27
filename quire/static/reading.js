// The reading list: what is being read, what comes next, what is finished, and the person's own lists.
import { addIcon } from './ideas.js';
import { BLOGS, permanent, shelves } from './lists.js';
import { reorder } from './reorder.js';
import { api, coverOf, dialog, fail, field, h, icon, menu, plural, sideways, toast } from './ui.js';

addIcon('list', '<path d="M9 6.500h11M9 12h11M9 17.500h11M4.500 6.500h.01M4.500 12h.01M4.500 17.500h.01"/>');

// q is what app.js lends.
export function readingList(q) {
  const { S } = q;
  const again = () => q.reload({ keep: true });
  const put = (l, ids, into) => api(`/api/lists/${l.id}/books`, { method: 'POST', json: { ids, into } }).then(again);
  async function add(l, ids) { try { await put(l, ids, true); toast(`${plural(ids.length, 'book')} added to ${l.name}`, { action: 'Undo', run: () => put(l, ids, false).catch(fail) }); } catch (e) { fail(e); } }
  async function mark(status, ids) { const then = status === 'read' ? q.finishing(ids) : () => {}; try { await api('/api/books/bulk', { method: 'POST', json: { ids, changes: { status } } }); await again(); then(); } catch (e) { fail(e); } }

  // The places that books can be picked for: a person's own list, and the lists by status.
  const onto = l => ({ name: l.name, has: b => !!b.lists?.includes(l.id), put: ids => put(l, ids, true) });
  const status = (key, name) => ({ name, has: b => b.status === key, put: async ids => { await api('/api/books/bulk', { method: 'POST', json: { ids, changes: { status: key } } }); await again(); } });

  function listDialog(l, ids) {
    const name = h('input', { value: l?.name || '', maxlength: 80, placeholder: 'Books for the summer' });
    dialog(l ? 'Rename list' : 'New list', field('Name', name), { save: l ? 'Save name' : 'Create list', onsave: async () => {
      const { id } = await api(`/api/lists${l ? `/${l.id}` : ''}`, { method: l ? 'PUT' : 'POST', json: { name: name.value } });
      if (ids?.length) await api(`/api/lists/${id}/books`, { method: 'POST', json: { ids } });
      await again();
      // A new list is empty, so the next thing is to put books on it.
      if (!l && !ids?.length) setTimeout(() => q.pick(onto({ id, name: name.value.trim() }), { fresh: true }));
    } });
  }
  const deleteList = l => dialog(`Delete \u201c${l.name}\u201d?`, h('p', {}, 'Its books stay in your library.'), { save: 'Delete list', onsave: async () => { await api(`/api/lists/${l.id}`, { method: 'DELETE' }); await q.go('reading'); } });
  const tools = l => [h('button', { class: 'plain', onclick: () => listDialog(l) }, icon('pencil'), 'Rename'), h('button', { class: 'plain', onclick: () => deleteList(l) }, 'Delete')];

  // Which lists some books are in, in a small menu beside what asked for it. Every tick counts at once.
  function listMenu(from, ids, now = []) {
    if (!from.hold && q.justShut()) return;
    const mine = new Set(now), box = h('div', { class: 'pick' }), name = h('input', { placeholder: 'New list', 'aria-label': 'New list', maxlength: 80 });
    let last = Promise.resolve();
    const later = work => { last = last.then(work).then(again).catch(fail).then(draw); };
    const draw = () => box.replaceChildren(...S.facets.lists.filter(l => l.name !== BLOGS || mine.has(l.id)).map(l => { const tick = h('input', { type: 'checkbox', checked: mine.has(l.id), onchange: () => later(async () => { const into = tick.checked; await api(`/api/lists/${l.id}/books`, { method: 'POST', json: { ids, into } }); mine[into ? 'add' : 'delete'](l.id); }) }); return h('label', {}, tick, icon('list'), h('span', {}, l.name)); }));
    const make = h('form', { onsubmit: e => { e.preventDefault(); const called = name.value.trim(); if (!called) return; name.value = ''; later(async () => { const { id } = await api('/api/lists', { method: 'POST', json: { name: called } }); await api(`/api/lists/${id}/books`, { method: 'POST', json: { ids } }); mine.add(id); }); } }, icon('plus'), name);
    draw();
    q.beside(from, 'Lists', from.closest?.('#actions') ? '#actions' : '#detail', box, make);
  }

  // How long is left, by the person's own reading speed. Only where the book has been counted.
  function left(b) {
    const read = b.place?.percent || 0, x = b.x?.edges, minutes = x ? x.words * (1 - read / 100) / x.speed : 0, tens = Math.max(10, Math.round(minutes / 10) * 10);
    return [read >= 1 ? `${Math.floor(read)}% read` : 'Just started', x && read < 99 && `about ${[tens >= 60 && `${Math.floor(tens / 60)} hr`, tens % 60 > 0 && `${tens % 60} min`].filter(Boolean).join(' ')} left`].filter(Boolean).join(', ');
  }
  const now = b => h('article', { class: 'card now', 'aria-label': `${b.title}, ${left(b)}`, ...q.common(b), draggable: 'false', tabindex: 0 }, h('div', { class: 'frame' }, coverOf(b)),
    h('div', {}, h('h3', { title: b.title }, b.title), h('p', {}, b.authors.join(', ') || 'Unknown author'), h('div', { class: 'far', 'aria-hidden': 'true' }, h('span', { style: { width: `${Math.max(2, b.place?.percent || 0)}%` } })), h('small', {}, left(b)),
      !b.formats.every(f => f.drm) && h('button', { onclick: e => { e.stopPropagation(); q.read(b.id); }, ondblclick: e => e.stopPropagation(), onkeydown: e => e.stopPropagation() }, b.place?.percent > 0 ? 'Continue' : 'Read')));

  // The books being read, the one nearest its end first. Dragging the row scrolls it.
  const nows = mine => sideways(h('div', { class: 'nows' }, mine.map(now)));
  const mineFirst = box => reorder(box, { pick: 'article.lit', scroller: document.querySelector('#content'), moved: all => { const ids = all.map(x => +x.dataset.list); S.facets.lists.sort((a, b) => ids.indexOf(a.id) - ids.indexOf(b.id)); api('/api/lists/order', { method: 'PUT', json: { ids } }).catch(fail); } });

  function draw(content, { books, parts }, later) {
    const by = new Map(books.map(b => [b.id, b]));
    // What is being read, in one row.
    const now = parts.find(p => p.key === 'reading'), mine = now.ids.map(i => by.get(i)), all = () => q.filter('status', 'reading');
    const reading = q.takesBooks(h('section', { class: 'part by-status reading', 'aria-label': 'Reading now' }, h('header', {}, h('h2', {}, now.total ? h('button', { onclick: all, title: 'Open Reading now' }, 'Reading now') : 'Reading now'), now.total > 0 && h('small', {}, now.total.toLocaleString()), h('i'),
      now.total > mine.length && h('button', { class: 'plain', onclick: all }, 'See all')), mine.length ? nows(mine) : h('p', { class: 'hint' }, 'Open a book, or set its status to Reading, and it shows up here.')), () => mark('reading', [...S.picked]));
    const lend = { open: l => q.filter('list', String(l.id)), read: q.read, make: () => listDialog(), takes: (el, l) => q.takesBooks(el, () => add(l, [...S.picked])),
      more: l => menu(`More for ${l.name}`, [h('button', { onclick: () => listDialog(l) }, 'Rename'), h('button', { class: 'danger', onclick: () => deleteList(l) }, 'Delete')]) };
    const some = key => { const p = parts.find(x => x.key === key), books = p.ids.map(i => by.get(i)); return { key, total: p.total, books, open: () => q.filter('status', key), press: key === 'want' && books.length > 0 && ['Read', () => q.read(books[0].id)], takes: el => q.takesBooks(el, () => mark(key, [...S.picked])) }; };
    const posts = { key: 'later', total: later.books.length, books: later.books, open: () => later.books.length ? q.filter('list', String(later.list)) : later.setUp(), press: later.books.length ? ['Read', () => q.read(later.books[0].id)] : ['Set it up', later.setUp], takes: el => el };
    const own = parts.filter(p => p.id).map(p => ({ l: { id: p.id, name: p.name }, total: p.total, books: p.ids.map(i => by.get(i)) }));
    content.replaceChildren(h('div', { class: 'readings' }, reading, h('section', { class: 'own' }, h('header', {}, h('h2', {}, 'Lists')), h('div', { class: 'own-and-fixed' }, mineFirst(shelves(own, lend)), permanent([some('want'), posts, some('read')])))));
  }
  return { draw, onto, status, listMenu, listDialog, tools };
}
