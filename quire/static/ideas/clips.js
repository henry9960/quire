import { api, dialog, fail, h, plural, toast } from '../ui.js';
import { addIcon, app, idea } from '../ideas.js';

addIcon('clip', '<path d="M7 3v14h14M3 7h14v14"/>');
const base = '/api/ideas/clips';
let count = null;  // { all, waiting } for the sidebar
const day = c => c.taken ? new Date(c.taken).toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' }) : 'No date';
const guessed = c => c.book && (c.how === 'time' || c.how === 'new');
const where = c => [day(c), c.percent !== null && `about ${Math.round(c.percent)}% in`, guessed(c) && 'book guessed from the time'].filter(Boolean).join(', ');

// Pictures are fetched with Quire's own header, once they come into view.
const seen = new IntersectionObserver(all => { for (const { isIntersecting, target } of all) if (isIntersecting) { seen.unobserve(target); load(target); } });
async function load(img) {
  try {
    const r = await fetch(img.dataset.src, { headers: { 'X-Quire': '1' } });
    if (!r.ok) throw new Error();
    img.addEventListener('load', () => URL.revokeObjectURL(img.src), { once: true });
    img.src = URL.createObjectURL(await r.blob());
  } catch { img.alt = 'This picture couldn\u2019t be opened.'; }
}
function picture(c, which, alt) {
  const img = h('img', { 'data-src': `${base}/${c.id}/${which}`, alt });
  seen.observe(img);
  return img;
}
const about = (c, title) => `Page clip${title ? ` from ${title}` : ''}, ${day(c)}`;

async function changed() {
  await learn();
  if (app.S.view === 'clips') app.go('clips');
  else if (app.S.detail) app.openDetail(app.S.detail).catch(fail);
}
async function learn() {
  try { const { clips } = await api(base); count = { all: clips.length, waiting: clips.filter(c => !c.book).length }; app.drawSections(); } catch { /* next time */ }
}
const put = async (c, book) => { await api(`${base}/${c.id}`, { method: 'PUT', json: { book } }); await changed(); };

function choose(c) {
  const list = h('div', { class: 'clips-books' }), input = h('input', { type: 'search', placeholder: 'Title or author', 'aria-label': 'Title or author' });
  let turn = 0;
  const find = async () => {
    const mine = ++turn;
    try {
      const { books } = await api(`/api/books?${new URLSearchParams({ q: input.value, limit: 12, sort: 'title' })}`);
      if (mine === turn) list.replaceChildren(...(books.length ? books.map(b => h('button', { type: 'button', onclick: () => { el.close(); put(c, b.id).catch(fail); } }, h('b', {}, b.title), h('small', {}, b.authors.join(', ')))) : [h('p', { class: 'hint' }, 'No book in your library matches that.')]));
    } catch (e) { fail(e); }
  };
  input.addEventListener('input', find);
  const el = dialog('Which book is this?', [input, list], { cancel: 'Close' });
  find();
}
function open(c, title) {
  const el = dialog(title || 'Which book is this?', [h('div', { class: 'clips-large' }, picture(c, 'large', about(c, title))), h('p', { class: 'hint' }, where(c)),
    guessed(c) && h('p', { class: 'hint' }, 'Quire couldn\u2019t find the words of this page in a book, so it went by what you were reading around then.')].filter(Boolean), {
    cancel: 'Close', wide: true,
    left: [
      h('button', { type: 'button', onclick: () => { el.close(); choose(c); } }, title ? 'Change the book' : 'Choose the book'),
      h('button', { type: 'button', onclick: () => save(c) }, 'Save a copy'),
      h('button', { type: 'button', class: 'danger', onclick: () => dialog('Delete this page clip?', h('p', {}, 'It goes from Quire for good. The screenshot on your Kindle stays there.'), { save: 'Delete', onsave: async () => { await api(`${base}/${c.id}`, { method: 'DELETE' }); el.close(); await changed(); } }) }, 'Delete'),
    ],
  });
}
function save(c) {
  const [input, el] = app.folderField('Folder');
  input.setAttribute('aria-label', 'Folder');
  dialog('Save a copy', el, { save: 'Save here', onsave: async () => { const { name } = await api(`${base}/${c.id}/save`, { method: 'POST', json: { folder: input.value } }); toast(`Saved as ${name}`); } });
}
const thumb = (c, title) => h('button', { class: 'clips-one', onclick: () => open(c, title) }, picture(c, 'small', about(c, title)), h('small', {}, where(c)));

async function draw(content) {
  const { clips, books } = await api(base);
  if (app.S.view !== 'clips') return;
  const known = new Map(books.map(b => [b.id, b])), waiting = clips.filter(c => !known.has(c.book)), filed = Map.groupBy(clips.filter(c => known.has(c.book)), c => c.book);
  if (!clips.length) return content.replaceChildren(h('div', { class: 'empty' }, h('h2', {}, 'No page clips yet'), h('p', {}, 'On your Kindle, tap two opposite corners of the screen at the same time to take a screenshot of the page. Then plug it in, and the picture is saved here with its book.')));
  content.replaceChildren(h('div', { class: 'page' }, h('header', {}, h('h2', {}, 'Page clips'), h('span', { class: 'hint' }, plural(clips.length, 'picture'))),
    waiting.length > 0 && [h('h3', {}, 'Which book is this?'), waiting.map(c => h('div', { class: 'clips-ask' }, thumb(c, ''), h('div', {},
      h('p', {}, c.likely.length ? 'You were reading these around then.' : 'Quire couldn\u2019t tell which book this is from.'),
      h('div', { class: 'row-of' }, c.likely.map(i => known.get(i)).filter(Boolean).map(b => h('button', { onclick: () => put(c, b.id).catch(fail) }, b.title)), h('button', { class: 'link', onclick: () => choose(c) }, c.likely.length ? 'Another book' : 'Choose the book')))))],
    [...filed].map(([id, all]) => [h('h3', {}, h('button', { class: 'link', onclick: () => app.openDetail(id).catch(fail) }, known.get(id).title)), h('div', { class: 'clips-strip' }, all.map(c => thumb(c, known.get(id).title)))])));
}

idea('clips', {
  nav: () => { if (!count) { count = { all: 0, waiting: 0 }; learn(); } return count.all ? [{ label: 'Page clips', icon: 'clip', n: count.waiting || count.all, view: 'clips' }] : []; },
  views: { clips: { title: 'Page clips', draw } },
  detail: b => {
    if (!b.x?.clips) return null;
    const strip = h('div', { class: 'clips-strip' });
    api(`${base}?book=${b.id}`).then(({ clips }) => strip.replaceChildren(...clips.map(c => thumb(c, b.title)))).catch(() => {});
    return h('div', { class: 'clips' }, h('h3', {}, 'Page clips'), strip);
  },
  synced: () => { learn().then(() => { if (app.S.view === 'clips') draw(app.content).catch(fail); }); return []; },
});
