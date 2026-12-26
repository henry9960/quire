import { api, dialog, fail, h, plural, toast } from '../ui.js';
import { app, idea } from '../ideas.js';

const post = (path, json = {}) => api(`/api/ideas/teach/${path}`, { method: 'POST', json });
const value = l => l.new.join(l.field === 'authors' ? ' and ' : ', ');
const books = n => plural(n, 'more book');
const asks = (l, n) => ({
  authors: `${books(n)} by ${l.old}. Change ${n === 1 ? 'it' : 'them'} too?`,
  series: `${books(n)} in the series ${l.old}. Change ${n === 1 ? 'it' : 'them'} too?`,
  publisher: `${books(n)} published by ${l.old}. Change ${n === 1 ? 'it' : 'them'} too?`,
  tags: l.new.length ? `${books(n)} tagged ${l.old}. Change ${n === 1 ? 'it' : 'them'} too?` : `${books(n)} tagged ${l.old}. Take the tag off ${n === 1 ? 'it' : 'them'} too?`,
})[l.field];
const NAMES = { authors: 'Author', series: 'Series', publisher: 'Publisher', tags: 'Tag' };

function show(l) {
  const boxes = l.books.map(() => h('input', { type: 'checkbox', checked: true })), later = h('input', { type: 'checkbox' });
  dialog(l.new.length ? `Change ${l.old} to ${value(l)}` : `Take off the tag ${l.old}`, [
    h('div', { class: 'teach-list' }, l.books.map((b, i) => h('label', { class: 'check' }, boxes[i], b.title, h('span', { class: 'hint' }, b.authors.join(', ') || 'Unknown author')))),
    h('label', { class: 'check teach-later' }, later, 'Do the same to books you add later', h('span', { class: 'hint' }, 'You can stop this in Design options, under Teach it once.')),
  ], { save: 'Change these books', onsave: async () => {
    const ids = l.books.filter((_, i) => boxes[i].checked).map(b => b.id);
    const r = await post('apply', { field: l.field, old: l.old, new: l.new, ids, remember: later.checked });
    await app.reload({ keep: true });
    // It stays until it's closed, because this is the only place to undo it.
    toast([(r.changed > 0 || !later.checked) && `${plural(r.changed, 'book')} changed`, later.checked && 'Books you add later will be corrected too'].filter(Boolean).join('. '), {
      sticky: true, list: r.errors, action: 'Undo', run: async () => { try { const back = await post(`undo/${r.undo}`); await app.reload({ keep: true }); toast(back.changed ? `${plural(back.changed, 'book')} changed back` : 'Undone'); } catch (e) { fail(e); } } });
  } });
}

idea('teach', {
  saved(id, before) {
    const { authors, series, publisher, tags } = before;
    post('offer', { book: id, before: { authors, series, publisher, tags } })
      .then(({ lessons }) => { for (const l of lessons) toast(asks(l, l.books.length), { action: 'Show', run: () => show(l) }); }).catch(fail);
  },
  async setup() {
    let rules;
    try { ({ rules } = await api('/api/ideas/teach/rules')); } catch (e) { return fail(e); }
    const box = h('div', { class: 'ways' });
    const draw = () => box.replaceChildren(...(rules.length ? rules.map(r => h('div', { class: 'way' }, h('div', {}, h('b', {}, r.new.length ? `${r.old} becomes ${value(r)}` : `${r.old} is taken off`), h('p', { class: 'hint' }, NAMES[r.field])),
      h('button', { type: 'button', 'aria-label': `Remove the rule for ${r.old}`, onclick: async () => { try { ({ rules } = await api(`/api/ideas/teach/rules/${r.n}`, { method: 'DELETE' })); draw(); } catch (e) { fail(e); } } }, 'Remove')))
      : [h('p', {}, 'No corrections are remembered yet. Correct a book in Edit details, and when Quire offers to change the others, tick \u201cDo the same to books you add later\u201d.')]));
    draw();
    dialog('Corrections for new books', [h('p', { class: 'hint' }, 'Quire makes these whenever you add books. Removing one leaves your books as they are.'), box], { cancel: 'Close' });
  },
});
