import { api, fail, h, plural } from '../ui.js';
import { app, idea } from '../ideas.js';

// What is being compared: found but not fetched yet (keys and books), or fetched (token).
let now = null, timer;
const post = (path, json) => api(`/api/ideas/translator${path}`, { method: 'POST', json });
const open = next => { now = next; app.go('translator'); };

async function begin(content) {
  try { now.token = (await post('/start', { keys: now.keys, books: now.books, title: now.title })).token; draw(content); } catch (e) { fail(e); if (!now?.keys.length) now = null; draw(content); }  // two library books would be tried again at once, for ever
}
async function pick(n, send, content) {
  try {
    const r = await post(`/set/${now.token}/pick`, { n }), sent = ids => { if (send) app.deliver(ids); if (app.S.view === 'translator') draw(content); };
    if (r.job) { app.after.set(r.job.id, sent); app.track(r.job); } else sent([r.book]);
  } catch (e) { fail(e); draw(content); }
}
function version(v, d, content) {
  const chosen = d.picked !== null, act = send => e => { for (const b of content.querySelectorAll('.translator-one button')) b.disabled = true; pick(v.n, send, content); e.target.blur(); };
  return h('section', { class: `translator-one${v.picked ? ' picked' : ''}`, 'aria-label': `Translation ${v.letter}` },
    h('h3', {}, chosen ? `${v.letter}, ${v.by ? `by ${v.by}` : 'translator not named'}` : v.letter, v.picked && h('span', { class: 'badge read' }, 'Your pick')),
    chosen && v.source && h('p', { class: 'hint' }, `From ${v.source}`),
    v.problem ? h('p', { class: 'hint' }, v.problem) : [h('div', { class: 'translator-text' }, v.text.map(t => h('p', {}, t))),
      !v.picked && h('div', { class: 'row-of' }, h('button', { class: chosen ? '' : 'primary', onclick: act(false) }, chosen ? 'Pick this one too' : 'Pick this one'), h('button', { onclick: act(true) }, 'Pick and send to Kindle'))]);
}
async function draw(content) {
  clearTimeout(timer);
  const page = (...kids) => { if (app.S.view === 'translator') content.replaceChildren(h('div', { class: 'page' }, h('header', {}, h('div', {}, h('h2', {}, now?.title ? `Translations of ${now.title}` : 'Compare translations'), h('p', { class: 'hint' }, 'The same opening from each, so you can choose by ear. The names appear once you\u2019ve picked.'))), ...kids)); };
  if (!now) return page(h('p', {}, 'Search for a classic in Find free books, or select two translations in your library, and choose Compare translations.'), h('button', { onclick: () => app.go('find') }, 'Find free books'));
  if (now.look) {
    const id = now.look;
    page(h('p', { class: 'hint', role: 'status' }, 'Looking in the free catalogues. Only the title and author are sent.'));
    try { Object.assign(now, await post('/look', { book: id }), { look: null, books: [id] }); } catch (e) { now = null; app.go('library'); return fail(e); }
  }
  if (!now.token) {
    const n = now.keys.length + now.books.length;
    if (n < 2) return page(now.problems?.map(p => h('p', { class: 'error' }, `${p.source}: ${p.message}`)) || '', h('p', {}, 'No other free translation was found. Newer ones are usually still in copyright.'), h('button', { onclick: () => app.go('find') }, 'Find free books'));
    if (!now.keys.length) return begin(content);  // nothing to download
    return page(h('p', {}, `${plural(now.keys.length, 'free translation')} found${now.books.length ? ', besides your own' : ''}. To compare the openings, Quire downloads ${n > 5 ? 'the first few' : now.keys.length === 1 ? 'it' : 'them'}. Only the one you pick is added to your library.`),
      h('button', { class: 'primary', onclick: e => { e.target.disabled = true; begin(content); } }, 'Get the openings'));
  }
  let d;
  try { d = await api(`/api/ideas/translator/set/${now.token}`); } catch (e) { now = null; draw(content); return fail(e); }
  if (app.S.view !== 'translator') return;
  if (['waiting', 'running'].includes(d.state)) {
    page(h('p', { class: 'hint', role: 'status' }, `Getting the openings, ${Math.min(d.done + 1, d.total)} of ${d.total}. Catalogues ask for a pause between downloads.`));
    timer = setTimeout(() => app.S.view === 'translator' && draw(content), 800);
    return;
  }
  if (d.state !== 'done') return page(h('p', { class: 'error' }, d.error || 'Stopped.'), h('button', { onclick: () => { now.token = null; draw(content); } }, 'Try again'));
  page(h('div', { class: 'translator-all' }, d.versions.map(v => version(v, d, content))), d.left > 0 && h('p', { class: 'hint' }, `${plural(d.left, 'more translation')} left out, to keep this readable.`));
}

idea('translator', {
  views: { translator: { title: 'Compare translations', draw } },
  detailActions: b => b.x?.translator && b.formats.some(f => !f.drm) && h('button', { onclick: () => open({ look: b.id, title: b.title, keys: [], books: [] }) }, 'Compare translations'),
  detail: b => b.x?.translator && h('p', { class: 'hint' }, `Translated by ${b.x.translator.by}`),
  // Offered where it makes sense: a known translation among them, or books with the same title.
  bulk: ids => {
    const books = ids.map(i => app.S.books.find(b => b.id === i)).filter(Boolean), titles = new Set(books.map(b => b.title.toLowerCase().split(/[:;(]/)[0].trim()));
    return ids.length > 1 && ids.length <= 5 && (titles.size === 1 || books.some(b => b.x?.translator)) && h('button', { onclick: () => open({ keys: [], books: ids, title: '' }) }, 'Compare translations');
  },
  find: () => {
    const box = h('div', { class: 'ways translator-found' }), keys = (app.S.hunt.results || []).map(f => f.key);
    if (keys.length < 2) return null;
    post('/groups', { keys }).then(({ works }) => box.replaceChildren(...works.slice(0, 4).map(w => h('div', { class: 'way' }, h('div', {}, h('b', {}, w.title), h('p', { class: 'hint' }, `${w.keys.length} translations, ${w.author || 'unknown author'}. Read the same opening from each before you choose.`)),
      h('button', { onclick: () => open({ keys: w.keys, books: [], title: w.title }) }, 'Compare translations'))))).catch(() => {});
    return box;
  },
});
