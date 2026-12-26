import { api, coverOf, fail, h, plural, toast } from '../ui.js';
import { addIcon, app, idea } from '../ideas.js';

addIcon('passages', '<path d="M4 5h16M4 10h7M4 15h5"/><circle cx="15.500" cy="14.500" r="4"/><path d="m18.500 17.500 2.500 2.500"/>');
// Kept while the person looks at a book and comes back.
const now = { text: '', found: null, busy: false, ticked: new Set(), extra: new Map() };
let box, timer;

const ask = (q, more = {}) => api(`/api/ideas/passages/search?${new URLSearchParams({ q, ...more })}`);
const here = () => app.S.view === 'passages' && box?.isConnected;

async function search(text) {
  if (!text.trim() || now.busy) return;
  Object.assign(now, { text, busy: true, found: null });
  now.ticked.clear(); now.extra.clear();
  results();
  try { now.found = await ask(text); } catch (e) { fail(e); }
  now.busy = false;
  if (here()) { results(); watch(now.found?.reading); }
}

// "Reading your books, 3 of 40", until they have all been read. Then the search is done again, if there was one.
const line = h('p', { class: 'hint', role: 'status' });
function watch(r, was = false) {
  clearTimeout(timer);
  line.textContent = r ? `Reading your books, ${r.done} of ${r.total}. Books it hasn\u2019t reached yet aren\u2019t searched.` : '';
  line.hidden = !r;
  if (!r) { if (was && now.found && !now.ticked.size) search(now.text); return; }
  timer = setTimeout(async () => { if (here()) try { watch((await api('/api/ideas/passages/reading')).reading, true); } catch { /* it says so elsewhere */ } }, 2500);
}

const place = p => [p.chapter, `${Math.floor(p.percent)}% in`].filter(Boolean).join(', ');
function passage(p) {
  const tick = h('input', { type: 'checkbox', checked: now.ticked.has(p.id), 'aria-label': `Choose the passage from ${place(p)}`, onchange: () => { now.ticked[tick.checked ? 'add' : 'delete'](p.id); bar(); } });
  return h('div', { class: 'passages-one' }, tick, h('div', { class: 'quote' }, p.parts.map(([t, hit]) => hit ? h('mark', {}, t) : t), h('small', {}, place(p))));
}
function book(b) {
  const extra = now.extra.get(b.id) || {}, get = async (kind, more) => {
    try { extra[kind] = (await ask(now.found.q, { book: b.id, ...more })).books[0]?.hits || []; now.extra.set(b.id, extra); el.replaceWith(book(b)); } catch (e) { fail(e); }
  };
  const later = b.state === 'unknown' ? `${plural(b.later, 'passage')} here, but Quire doesn\u2019t know how far you\u2019ve read` : 'Later in the book than you\u2019ve read';
  const el = h('section', { class: 'passages-book' },
    h('header', {}, h('div', { class: 'passages-cover' }, coverOf(b)), h('div', {}, h('h3', {}, h('button', { class: 'link', onclick: () => app.openDetail(b.id).catch(fail) }, b.title)),
      h('p', { class: 'hint' }, [b.authors.join(', ') || 'Unknown author', b.state === 'unread' && 'you haven\u2019t started this one'].filter(Boolean).join(', ')))),
    (extra.all || b.hits).map(passage),
    b.more > 0 && !extra.all && h('button', { class: 'passages-more', onclick: () => get('all', {}) }, 'Show more from this book'),
    b.later > 0 && !extra.later && h('p', { class: 'hint passages-later' }, `${later}: `, h('button', { class: 'link', 'aria-label': `Show later passages from ${b.title}`, onclick: () => get('later', { later: 1 }) }, 'show')),
    extra.later && [h('p', { class: 'hint passages-later' }, later), extra.later.map(passage)]);
  return el;
}

const list = h('div'), picked = h('div', { class: 'row-of passages-bar', hidden: true });
function bar() {
  const n = now.ticked.size;
  picked.hidden = !n;
  picked.replaceChildren(h('b', {}, `${plural(n, 'passage')} chosen`), h('button', { class: 'primary', onclick: send }, n === 1 ? 'Send this to my Kindle' : 'Send these to my Kindle'), h('button', { onclick: () => { now.ticked.clear(); results(); } }, 'Clear'));
}
async function send(e) {
  const button = e.target;
  button.disabled = true;
  try {
    const r = await api('/api/ideas/passages/send', { method: 'POST', json: { q: now.found.q, ids: [...now.ticked] } });
    if (r.job) app.track(r.job); else toast(`${r.title} is ready. It goes to your Kindle the next time you plug it in.`);
    now.ticked.clear(); results();
  } catch (x) { button.disabled = false; fail(x); }
}
function results() {
  const { found, busy } = now;
  bar();
  list.replaceChildren(...(busy ? [h('p', { class: 'hint' }, 'Looking through your books.')]
    : !found ? [h('p', { class: 'hint' }, app.S.facets?.total ? 'Type a thought, a question or a few words, and the closest passages appear here. Put words in quotation marks to find exactly those.' : 'Your library is empty. Add some books, and you can search inside them here.')]
      : found.books.length ? found.books.map(book) : [h('p', {}, found.reading ? 'Nothing found yet. Quire is still reading your books.' : 'None of your books say anything like that. Try fewer words, or other ones.')]));
}

idea('passages', {
  nav: () => [{ label: 'Search inside books', icon: 'passages', view: 'passages' }],
  views: {
    passages: {
      title: 'Search inside books',
      draw: async content => {
        const input = h('input', { type: 'search', value: now.text, placeholder: 'What do my books say about\u2026', 'aria-label': 'What to look for', autocomplete: 'off', maxlength: 500 });
        box = h('div', { class: 'page' }, h('header', {}, h('div', {}, h('h2', {}, 'What do my books say about this?'), h('p', { class: 'hint' }, 'Finds passages in the books you own. Nothing leaves this computer.'))),
          h('form', { class: 'find', onsubmit: e => { e.preventDefault(); search(input.value); } }, input, h('button', { class: 'primary' }, 'Search')), line, picked, list);
        line.hidden = true;
        content.replaceChildren(box);
        results();
        input.focus();
        const { reading } = await api('/api/ideas/passages/reading');
        if (here()) watch(reading);
      },
    },
  },
});
