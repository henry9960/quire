// The reading list: what is being read, what comes next, what is finished, and the person's own lists.
import { addIcon } from './ideas.js';
import { shelves } from './lists.js';
import { api, coverOf, dialog, fail, field, h, icon, menu, plural, prefs, savePrefs, sideways, toast } from './ui.js';

addIcon('list', '<path d="M9 6.500h11M9 12h11M9 17.500h11M4.500 6.500h.01M4.500 12h.01M4.500 17.500h.01"/>');
const SHOWN = 12;  // in each part, before "See all"
const NOTHING = { reading: 'Open a book, or set its status to Reading, and it shows up here.', want: 'Every book you add waits here until you open it.', read: 'Books you finish go here by themselves.' };

// q is what app.js lends.
export function readingList(q) {
  const { S } = q;
  const again = () => q.reload({ keep: true });
  const put = (l, ids, into) => api(`/api/lists/${l.id}/books`, { method: 'POST', json: { ids, into } }).then(again);
  async function add(l, ids) { try { await put(l, ids, true); toast(`${plural(ids.length, 'book')} added to ${l.name}`, { action: 'Undo', run: () => put(l, ids, false).catch(fail) }); } catch (e) { fail(e); } }
  async function mark(status, ids) { try { await api('/api/books/bulk', { method: 'POST', json: { ids, changes: { status } } }); await again(); } catch (e) { fail(e); } }

  function listDialog(l, ids) {
    const name = h('input', { value: l?.name || '', maxlength: 80, placeholder: 'Books for the summer' });
    dialog(l ? 'Rename list' : 'New list', field('Name', name), { save: l ? 'Save name' : 'Create list', onsave: async () => {
      const { id } = await api(`/api/lists${l ? `/${l.id}` : ''}`, { method: l ? 'PUT' : 'POST', json: { name: name.value } });
      if (ids?.length) await api(`/api/lists/${id}/books`, { method: 'POST', json: { ids } });
      await again();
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
    const draw = () => box.replaceChildren(...S.facets.lists.map(l => { const tick = h('input', { type: 'checkbox', checked: mine.has(l.id), onchange: () => later(async () => { const into = tick.checked; await api(`/api/lists/${l.id}/books`, { method: 'POST', json: { ids, into } }); mine[into ? 'add' : 'delete'](l.id); }) }); return h('label', {}, tick, icon('list'), h('span', {}, l.name)); }));
    const make = h('form', { onsubmit: e => { e.preventDefault(); const called = name.value.trim(); if (!called) return; name.value = ''; later(async () => { const { id } = await api('/api/lists', { method: 'POST', json: { name: called } }); await api(`/api/lists/${id}/books`, { method: 'POST', json: { ids } }); mine.add(id); }); } }, icon('plus'), name);
    draw();
    q.beside(from, 'Lists', from.closest?.('#actions') ? '#actions' : '#detail', box, make);
  }

  // How long is left, by the person's own reading speed. Only where the book has been counted.
  function left(b) {
    const read = b.place?.percent || 0, x = b.x?.edges, minutes = x ? x.words * (1 - read / 100) / x.speed : 0, tens = Math.max(10, Math.round(minutes / 10) * 10);
    return [read >= 1 ? `${Math.floor(read)}% read` : 'Just started', x && read < 99 && `about ${[tens >= 60 && `${Math.floor(tens / 60)} hr`, tens % 60 > 0 && `${tens % 60} min`].filter(Boolean).join(' ')} left`].filter(Boolean).join(', ');
  }
  const now = b => h('article', { class: 'card now', 'aria-label': `${b.title}, ${left(b)}`, ...q.common(b), tabindex: 0 }, h('div', { class: 'frame' }, coverOf(b)),
    h('div', {}, h('h3', { title: b.title }, b.title), h('p', {}, b.authors.join(', ') || 'Unknown author'), h('div', { class: 'far', 'aria-hidden': 'true' }, h('span', { style: { width: `${Math.max(2, b.place?.percent || 0)}%` } })), h('small', {}, left(b)),
      !b.formats.every(f => f.drm) && h('button', { onclick: e => { e.stopPropagation(); q.read(b.id); }, ondblclick: e => e.stopPropagation(), onkeydown: e => e.stopPropagation() }, b.place?.percent > 0 ? 'Continue' : 'Read')));
  const small = (b, stars) => { const el = q.card(b); el.tabIndex = 0; if (stars && b.rating) el.append(h('span', { class: 'gave', role: 'img', 'aria-label': plural(b.rating, 'star') }, Array.from({ length: b.rating }, () => icon('star')))); return el; };

  function draw(content, { books, parts }) {
    const by = new Map(books.map(b => [b.id, b]));
    const part = p => {
      const mine = p.ids.map(i => by.get(i)), all = () => q.filter('status', p.key), title = { reading: 'Reading now', read: 'Completed' }[p.key];
      const el = h('section', { class: `part by-status ${p.key}`, 'aria-label': title }, h('header', {}, h('h2', {}, p.total ? h('button', { onclick: all, title: `Open ${title}` }, title) : title), p.total > 0 && h('small', {}, p.total.toLocaleString()), h('i'),
        p.total > SHOWN && h('button', { class: 'plain', onclick: all }, 'See all')),
      mine.length ? h('div', { class: p.key === 'reading' ? 'nows' : 'grid' }, mine.slice(0, SHOWN).map(b => p.key === 'reading' ? now(b) : small(b, p.key === 'read'))) : h('p', { class: 'hint' }, NOTHING[p.key]));
      return q.takesBooks(el, () => mark(p.key, [...S.picked]));
    };
    // Everything that is waiting would push the rest off the page, so it is one low row until somebody opens it.
    const waiting = p => {
      const mine = p.ids.map(i => by.get(i)), wide = !!prefs.view.waiting, all = () => q.filter('status', 'want'), rest = p.total - mine.length;
      const el = h('section', { class: 'part by-status want', 'aria-label': 'Want to read' }, h('header', {}, h('h2', {}, p.total ? h('button', { onclick: all, title: 'Open Want to read' }, 'Want to read') : 'Want to read'), p.total > 0 && h('small', {}, p.total.toLocaleString()), h('i'),
        p.total > 0 && h('button', { class: 'plain', 'aria-expanded': String(wide), onclick: () => { prefs.view.waiting = !wide; savePrefs(); morph(() => el.replaceWith(waiting(p))); } }, wide ? 'Show less' : 'Show more')),
      !mine.length ? h('p', { class: 'hint' }, NOTHING.want) : wide ? h('div', { class: 'grid' }, mine.map(b => small(b)))
        : sideways(h('div', { class: 'waiting' }, mine.map(b => h('div', { ...q.common(b), class: 'waits', role: 'button', tabindex: 0, title: b.title, 'aria-label': b.title }, coverOf(b))), rest > 0 && h('button', { class: 'waits more', onclick: all, title: `See all ${p.total}` }, `+${rest}`))),
      wide && rest > 0 && h('button', { class: 'plain', onclick: all }, `See all ${p.total}`));
      return q.takesBooks(el, () => mark('want', [...S.picked]));
    };
    const morph = change => document.startViewTransition && !matchMedia('(prefers-reduced-motion: reduce)').matches ? document.startViewTransition(change) : change();
    const lend = { open: l => q.filter('list', String(l.id)), read: q.read, make: () => listDialog(), takes: (el, l) => q.takesBooks(el, () => add(l, [...S.picked])),
      more: l => menu(`More for ${l.name}`, [h('button', { onclick: () => listDialog(l) }, 'Rename'), h('button', { class: 'danger', onclick: () => deleteList(l) }, 'Delete')]) };
    const own = parts.filter(p => p.id);
    content.replaceChildren(h('div', { class: 'readings' }, part(parts.find(p => p.key === 'reading')), h('section', { class: 'own' }, h('header', {}, h('h2', {}, 'Your lists')),
        shelves(own.map(p => ({ l: { id: p.id, name: p.name }, total: p.total, books: p.ids.map(i => by.get(i)) })), lend)),
      waiting(parts.find(p => p.key === 'want')), part(parts.find(p => p.key === 'read'))));
  }
  return { draw, listMenu, listDialog, tools };
}
