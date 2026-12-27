// What a search finds inside the books, under the books it finds by title.
import { api, coverOf, fail, h, icon, plural } from './ui.js';
import { openReader } from './reader.js';

// q is what app.js lends: text() is what is searched for, among() the filters that are on, and drawn() draws the page again.
export function insideBooks(q) {
  const S = { key: '', got: null, more: new Map() };
  let turn = 0, again;
  const key = () => JSON.stringify([q.text().trim(), q.among()]);
  const ask = extra => api(`/api/inside?${new URLSearchParams({ q: q.text(), among: q.among(), ...extra })}`);

  async function look() {
    clearTimeout(again);
    const now = key(), mine = ++turn;
    if (now !== S.key) { S.key = now; S.got = null; S.more.clear(); }
    if (q.text().trim().length < 2) { S.got = null; return; }
    let got;
    try { got = await ask(); } catch (e) { if (mine === turn) { S.got = { total: 0, books: [], reading: 0 }; q.drawn(); fail(e); } return; }
    if (mine !== turn || key() !== now) return;
    const same = JSON.stringify(got) === JSON.stringify(S.got);
    S.got = got;
    if (!same) q.drawn();
    if (got.reading) again = setTimeout(() => { if (key() === now && q.here()) look(); }, 2500);  // books added a moment ago are still being read
  }

  async function open(b, p) {
    try { await openReader(b.id, q.closed, { ...await api(`/api/inside/place?${new URLSearchParams({ q: q.text(), book: b.id, n: p.n })}`), from: 'Results' }); } catch (e) { fail(e); }
  }
  const words = text => text.map((t, i) => i % 2 ? h('mark', {}, t) : t);
  const place = (b, p) => h('button', { class: 'place', onclick: () => open(b, p) }, h('span', {}, words(p.text)), h('small', {}, p.chapter || (p.percent < 1 ? 'At the start' : `${p.percent}% in`)));
  async function all(b, el) {
    el.disabled = true;
    try { const [full] = (await ask({ book: b.id })).books; if (full) { S.more.set(b.id, full.places); q.drawn(); } } catch (e) { fail(e); el.disabled = false; }
  }
  const book = b => {
    const shown = S.more.get(b.id) || b.places, left = b.count - shown.length;
    return h('article', { 'data-book': b.id }, h('button', { class: 'front-of', 'aria-label': `Show ${b.title}`, onclick: () => q.show(b.id) }, coverOf(b)),
      h('div', {}, h('header', {}, h('h3', { title: b.title }, b.title), h('small', {}, [b.authors[0], plural(b.count, 'passage')].filter(Boolean).join(', '))),
        shown.map(p => place(b, p)), left > 0 && !S.more.has(b.id) && h('button', { class: 'plain', onclick: e => all(b, e.currentTarget) }, left === 1 ? 'Show 1 more' : `Show ${Math.min(left, 200 - shown.length)} more`)));
  };
  // The part of the page for it, or nothing.
  function part() {
    const got = S.key === key() && S.got;
    if (!got || !(got.total || got.reading)) return null;
    return h('section', { class: 'inside', 'aria-label': 'Inside your books' }, h('header', {}, h('h2', {}, 'Inside your books'), got.total > 0 && h('small', {}, got.total > got.books.length ? `The first ${got.books.length} of ${plural(got.total, 'book')}` : `In ${plural(got.total, 'book')}`)),
      got.books.map(book), got.reading > 0 && h('p', { class: 'hint', role: 'status' }, `Quire is still reading ${plural(got.reading, 'book')}, so there may be more in a moment.`));
  }
  const jump = () => h('button', { class: 'plain to-inside', onclick: () => document.querySelector('.inside')?.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' }) }, icon('book'), `Inside ${plural(S.got.total, 'book')} too`);
  return { look, part, jump, waiting: () => q.text().trim().length > 1 && !(S.key === key() && S.got), any: () => S.key === key() && S.got?.total > 0 };
}
