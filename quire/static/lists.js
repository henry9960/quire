// The person's own lists, each a wide card in the light of the book that comes next. A list is { l: { id, name }, total, books }.
import { coverOf, h, icon, plural } from './ui.js';

const done = b => b.status === 'read' || (b.place?.percent || 0) >= 98;
const tens = m => Math.max(10, Math.round(m / 10) * 10), time = m => m < 1 ? '' : m >= 600 ? `${Math.round(m / 60)} hr` : [tens(m) >= 60 && `${Math.floor(tens(m) / 60)} hr`, tens(m) % 60 > 0 && `${tens(m) % 60} min`].filter(Boolean).join(' ');
function sum({ total, books }) {
  const left = books.reduce((a, b) => a + (done(b) || !b.x?.edges ? 0 : b.x.edges.words / b.x.edges.speed * (1 - (b.place?.percent || 0) / 100)), 0), read = books.filter(done).length;
  const next = books.find(b => !done(b) && b.status === 'reading') || books.find(b => !done(b));
  return { read, left: time(left), next, all: total > 0 && read === total, part: total ? read / total : 0 };
}
const facts = (x, s) => !x.total ? 'Nothing here yet' : s.all ? `${plural(x.total, 'book')}, all finished` : [plural(x.total, 'book'), s.read > 0 && `${s.read} finished`, s.left && `${s.left} left`].filter(Boolean).join(', ');

// q lends open(list), read(id), more(list) for its menu, takes(el, list) so that books can be dropped on it, and make().
export function shelves(lists, q) {
  const card = x => {
    const s = sum(x), first = s.next || x.books[0];
    return q.takes(h('article', { class: 'lit', 'data-list': x.l.id, 'aria-label': `${x.l.name}, ${facts(x, s)}` }, h('span', { class: 'haze', 'aria-hidden': 'true' }, first && coverOf(first)), h('button', { class: 'open', 'aria-label': `Open ${x.l.name}`, onclick: () => q.open(x.l) }),
      h('div', { class: 'says' }, h('b', {}, x.l.name), h('small', {}, facts(x, s)), x.total > 0 && h('span', { class: 'far' }, h('span', { style: { width: `${100 * s.part}%` } })),
        h('div', { class: 'next' }, s.next ? [h('button', { onclick: () => q.read(s.next.id) }, s.next.place?.percent > 0 ? 'Continue' : 'Read'), h('span', { title: s.next.title }, s.next.title)] : h('span', {}, x.total ? 'You finished them all' : 'Drag books here, or right-click one and choose Add to a list.'))),
      h('div', { class: 'deck' }, x.books.slice(0, 4).reverse().map(b => h('span', {}, coverOf(b)))), q.more(x.l)), x.l);
  };
  return h('div', { class: 'lits' }, lists.map(card), h('button', { class: 'lit', onclick: q.make }, icon('plus'), h('b', {}, 'New list')));
}

// The list that saved web pages go on, by the name that library.py gives it.
export const BLOGS = 'Blogs to read';
// The three lists that are always there. They can't be renamed or deleted, and fill themselves: { key, total, books, open, press, takes }.
const FIXED = {
  want: ['Want to read', 'mark', 'book', 'Every book you add waits here until you open it.'],
  later: [BLOGS, 'later', 'post', 'Posts and pages you save wait here.'],
  read: ['Completed', 'check', 'book', 'Books you finish go here by themselves.'],
};
export function permanent(all) {
  const card = x => {
    const [name, pic, one, nothing] = FIXED[x.key], first = x.books[0], s = sum(x), said = !x.total ? 'Nothing here yet' : [plural(x.total, one), x.key !== 'read' && x.books.length === x.total && s.left && `${s.left} to read`].filter(Boolean).join(', ');
    return x.takes(h('article', { class: `perm ${x.key}`, 'aria-label': `${name}, ${said}` }, h('span', { class: 'perm-haze', 'aria-hidden': 'true' }, first && coverOf(first)), h('button', { class: 'open', 'aria-label': `Open ${name}`, onclick: x.open }), h('span', { class: 'seal', 'aria-hidden': 'true' }, icon(pic)),
      h('div', { class: 'says' }, h('b', {}, name), h('small', {}, said), h('div', { class: 'next' }, x.press && h('button', { onclick: x.press[1] }, x.press[0]), h('span', { title: first?.title }, !first ? nothing : x.key === 'read' ? `Last one: ${first.title}` : first.title))),
      h('div', { class: 'pile', 'aria-hidden': 'true' }, x.books.slice(0, 3).reverse().map(b => h('span', {}, coverOf(b))))));
  };
  return h('div', { class: 'perms' }, all.map(card));
}
