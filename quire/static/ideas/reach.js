import { api, dialog, fail, field, h, toast } from '../ui.js';
import { app, idea } from '../ideas.js';

const away = (name, url) => h('a', { class: 'button', href: url, target: '_blank', rel: 'noopener noreferrer' }, name);
const way = (title, text, ...action) => h('div', { class: 'way reach-way' }, h('div', {}, h('b', {}, title), h('p', { class: 'hint' }, text)), h('div', { class: 'row-of' }, action));
const STATE = { yes: 'Yes, you own it', maybe: 'You own it, but it may not open', locked: 'You own it, but it\u2019s locked', no: 'You own it, but not for Kindle' };
const LAW = { free: 'Probably out of copyright', not: 'Probably still in copyright', unknown: 'Copyright not known' };

// Everything there is to say about one title. `close` shuts the dialog it stands in, if any.
function answer(d, close = () => {}) {
  const get = async (f, then) => {
    try { const { job } = await api('/api/get', { method: 'POST', json: { key: f.key } }); if (then) app.after.set(job.id, then); close(); app.track(job); } catch (e) { fail(e); }
  };
  const free = h('div', { class: 'ways', 'aria-live': 'polite' });
  const look = h('button', { type: 'button', class: d.owned.some(b => b.state === 'yes') ? '' : 'primary', onclick: async () => {
    look.disabled = true; look.textContent = 'Looking';
    try { show(await api('/api/ideas/reach/online', { method: 'POST', json: { title: d.title, author: d.author } })); } catch (e) { look.disabled = false; look.textContent = 'Look online'; fail(e); }
  } }, 'Look online');
  free.append(way('Is it free?', 'Looks in your free catalogues, and asks Open Library when the author died. Only the title and author are sent.', look));
  const show = r => free.replaceChildren(...[
    way(LAW[r.copyright.state], r.copyright.text),
    r.problems.length > 0 && r.problems.map(p => h('p', { class: 'error' }, `${p.source}: ${p.message}`)),
    r.results.length ? r.results.map(f => way(f.title, [f.authors.join(', ') || 'Unknown author', f.source_name, f.format.toUpperCase(), f.language].filter(Boolean).join(', '),
      h('button', { type: 'button', onclick: () => get(f) }, 'Get'), h('button', { type: 'button', class: 'primary', onclick: () => get(f, app.deliver) }, 'Get and send')))
      : way('Not in your free catalogues', 'Neither the built-in catalogues nor any you added have it.'),
    r.results.length > 0 && r.copyright.state === 'not' && h('p', { class: 'hint' }, `Free catalogues go by the law where they are, usually the US. In ${r.country} it may not be yours to download.`),
  ].flat().filter(Boolean));
  return h('div', { class: 'ways reach' },
    d.owned.map(b => way(STATE[b.state], h('span', {}, h('b', {}, b.title), b.authors.length ? `, ${b.authors.join(', ')}. ` : '. ', b.text), h('button', { type: 'button', onclick: () => { close(); app.openDetail(b.id).catch(fail); } }, 'Show it'))),
    !d.owned.length && way('You don\u2019t own it', 'There\u2019s nothing like it in your library.'), free,
    way('Borrow', d.links.borrow.text, d.links.borrow.to.map(x => away(x.name, x.url))),
    d.links.buy.map(x => way(`Buy from ${x.name}`, x.text, away('Search', x.url))),
    h('p', { class: 'hint' }, `Links open in your browser. Answers are for ${d.country}. `, h('button', { type: 'button', class: 'link', onclick: () => setup() }, 'Change')));
}
const ask = (title, author) => api(`/api/ideas/reach/ask?${new URLSearchParams({ title, author })}`);

function open(title = '', author = '') {
  const t = h('input', { value: title, autocomplete: 'off' }), a = h('input', { value: author, autocomplete: 'off' }), out = h('div');
  const go = async () => { if (t.value.trim() || a.value.trim()) out.replaceChildren(answer(await ask(t.value, a.value), () => el.close())); };
  const el = dialog('Can I read this on my Kindle?', [h('div', { class: 'pair' }, field('Title', t), field('Author', a)), h('div', {}, h('button', { type: 'button', onclick: () => go().catch(fail) }, 'Check')), out], { cancel: 'Close', wide: true });
  for (const i of [t, a]) i.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); go().catch(fail); } });
  if (title || author) go().catch(fail);
}
app.canIRead = open;  // the reading list opens it too

async function setup() {
  let s;
  try { s = await api('/api/ideas/reach/settings'); } catch (e) { return fail(e); }
  const country = h('select', {}, Object.entries(s.countries).map(([k, v]) => h('option', { value: k, selected: k === s.country }, v))), library = h('input', { value: s.library, placeholder: 'https://', autocomplete: 'off' });
  dialog('Can I read this on my Kindle?', [field('Your country', country, 'Decides which copyright rules and shops are used.'),
    field('Your library\u2019s search page', library, 'Optional. Search for anything on your library\u2019s website, copy the address, and put {words} where your search words are.')],
  { onsave: async () => { await api('/api/ideas/reach/settings', { method: 'PUT', json: { country: country.value, library: library.value } }); toast('Saved'); if (app.S.view === 'find') app.go('find'); } });
}

idea('reach', {
  setup,
  findIntro: () => h('p', { class: 'reach-intro' }, h('button', { class: 'link', onclick: () => open(app.S.hunt.text) }, 'Can I read this on my Kindle?'), h('span', { class: 'hint' }, ' Checks what you own, what\u2019s free, and where to borrow or buy.')),
  find: text => {
    const box = h('section', { class: 'reach-under' }, h('h3', {}, 'Other ways to get it'));
    ask(text, '').then(d => box.append(answer(d))).catch(e => box.append(h('p', { class: 'error' }, e.message)));
    return box;
  },
});
