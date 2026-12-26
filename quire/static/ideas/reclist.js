import { api, dialog, fail, h, plural, toast } from '../ui.js';
import { addIcon, app, idea, on } from '../ideas.js';

addIcon('reclist', '<path d="M5 4h11v16l-5.500-3.500L5 20zM19.500 7v9M9 8.500h3M9 12h3"/>');
let timer;

const post = (path, method, json) => api(`/api/ideas/reclist${path}`, { method, json });
function find(e) {
  if (on('reach') && app.canIRead) return app.canIRead(e.title, e.author);
  app.S.hunt = { text: `${e.title} ${e.author}`.trim(), results: null, problems: [], busy: false };
  app.go('find');
}
async function refuse(e, content) {
  try {
    await post('/no', 'POST', { title: e.title, author: e.author });
    await draw(content);
    toast(`${e.title} won\u2019t be listed again`, { action: 'Undo', run: () => post('/no', 'POST', { title: e.title, author: e.author, undo: true }).then(() => app.S.view === 'reclist' && draw(content)).catch(fail) });
  } catch (x) { fail(x); }
}
function entry(e, content) {
  const where = s => `${s.title}${s.chapter ? `, ${s.chapter}` : ''}, ${Math.floor(s.percent)}% in`;
  const said = s => h('div', { class: 'quote' }, s.text, h('small', {}, h('button', { class: 'link', onclick: () => app.openDetail(s.book).catch(fail) }, where(s))));
  return h('section', { class: 'reclist-one' },
    h('header', {}, h('div', {}, h('h3', {}, e.title), h('p', { class: 'hint' }, [e.author || 'Author not named', e.books > 1 && `in ${e.books} of your books`].filter(Boolean).join(', '))),
      h('div', { class: 'row-of' }, e.owned ? h('button', { onclick: () => app.openDetail(e.owned).catch(fail) }, 'You own it') : h('button', { onclick: () => find(e), 'aria-label': `Find ${e.title}` }, 'Find it'),
        h('button', { onclick: () => refuse(e, content), 'aria-label': `Not interested in ${e.title}` }, 'Not interested'))),
    e.said.slice(0, 2).map(said), e.said.length > 2 && h('details', {}, h('summary', { class: 'hint' }, `${e.said.length - 2} more`), e.said.slice(2).map(said)));
}
function choose(unread, content) {
  const boxes = unread.map(b => [b, h('input', { type: 'checkbox', checked: b.whole })]);
  dialog('Look all the way through', [h('p', { class: 'hint' }, 'Quire stops at the page you\u2019ve reached, so nothing is given away. Tick the books where that doesn\u2019t matter, such as non-fiction.'),
    h('div', { class: 'pick' }, boxes.map(([b, box]) => h('label', {}, box, h('span', {}, b.title, ' ', h('span', { class: 'hint' }, b.more ? `${plural(b.more, 'mention')} further on` : ''))))) ],
  { save: 'Save', onsave: async () => { show(content, await post('/whole', 'PUT', { ids: boxes.filter(([, box]) => box.checked).map(([b]) => b.id) })); } });
}
function show(content, d) {
  if (app.S.view !== 'reclist') return;
  const main = d.entries.filter(e => !e.listed), lists = d.entries.filter(e => e.listed), closed = d.unread.filter(b => !b.whole);
  content.replaceChildren(h('div', { class: 'page' },
    h('header', {}, h('div', {}, h('h2', {}, 'Your books\u2019 reading list'), h('p', { class: 'hint' }, 'Books that your own books recommend or mention, up to where you\u2019ve read.')),
      d.unread.length > 0 && h('button', { onclick: () => choose(d.unread, content) }, 'Choose books to look all through')),
    d.reading && h('p', { class: 'hint', role: 'status' }, `Reading your books, ${d.reading.done} of ${d.reading.total}.`),
    main.map(e => entry(e, content)),
    !main.length && h('p', {}, lists.length ? 'None of your books recommend another in passing yet. Their own reading lists are below.' : d.reading ? 'Nothing found yet.' : closed.length ? `Nothing in what you\u2019ve read so far. ${plural(closed.length, 'book')} you haven\u2019t finished ${closed.length === 1 ? 'mentions' : 'mention'} others: choose them above to see those now.` : 'None of your books mention others by name yet. This fills up as you finish more books, and non-fiction mentions the most.'),
    lists.length > 0 && h('details', { class: 'reclist-lists', open: !main.length }, h('summary', {}, `From bibliographies and further reading (${lists.length})`), lists.map(e => entry(e, content)))));
  clearTimeout(timer);
  if (d.reading) timer = setTimeout(() => { if (app.S.view === 'reclist' && !document.querySelector('dialog[open]')) draw(content).catch(fail); }, 4000);
}
async function draw(content) { const top = content.scrollTop; show(content, await api('/api/ideas/reclist/list')); content.scrollTop = top; }

idea('reclist', {
  nav: () => [{ label: 'Reading list', icon: 'reclist', view: 'reclist' }],
  views: { reclist: { title: 'Your books\u2019 reading list', draw } },
});
