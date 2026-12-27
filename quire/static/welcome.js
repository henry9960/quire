// The guide somebody sees the first time: an e-reader, Z-Library, a few books and how fast they read. Every step can be passed over.
import { coverOf as found } from './explore.js';
import { slate } from './folders.js';
import { api, fail, h, icon, mac, plural, prefs, savePrefs, toast } from './ui.js';

const STEPS = ['Welcome', 'Your e-reader', 'Z-Library', 'First books', 'Reading speed', 'Ready'], MOST = 10;
// Books nearly everybody knows. Their covers are on this computer before the guide shows them, so none arrives late.
let HITS = [];
const TIMED = [[3, 320], [1, 476], [5, 612]], local = b => `/covers/welcome/${b.key.slice(6)}.jpg`, small = b => b.near ? b.cover.replace(/.*\/id\/(\d+)-L\.jpg$/, '/covers/$1-M.jpg') : b.cover?.replace('-L.jpg', '-M.jpg');
const held = new Map();  // pictures that were decoded, kept so that the page can draw them at once
function ready(src) { if (!held.has(src)) { const i = new Image(); i.src = src; held.set(src, i.decode().then(() => i, () => held.delete(src))); } return held.get(src); }
// A cover, or the book's name on its colour where there is none.
function jacket(b) {
  const src = b.colour ? b.here && local(b) : small(b), pic = src && h('img', { alt: '', draggable: 'false', decoding: 'sync', src });
  pic && pic.addEventListener('error', () => pic.remove());
  return h('span', { class: 'jacket', style: { '--c': b.colour || '#39506e' } }, h('b', {}, b.title), h('small', {}, b.authors[0] || ''), pic);
}
// The tick of the last step.
function tick() {
  const el = h('span', { class: 'done' }, Array.from({ length: 12 }, (_, i) => h('i', { style: { '--a': `${i * 30 + 12}deg`, '--far': `${i % 2 ? -78 : -96}px`, '--d': `${i % 3 * 40}ms`, '--c': ['#7df0b2', '#ffd66b', '#7ab8ff', '#ff9fb6'][i % 4] } })));
  el.insertAdjacentHTML('afterbegin', `<svg viewBox="0 0 92 92"><defs><linearGradient id="tick-green" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#54dc92"/><stop offset="1" stop-color="#159455"/></linearGradient><linearGradient id="tick-shine" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#fff" stop-opacity=".5"/><stop offset=".55" stop-color="#fff" stop-opacity="0"/></linearGradient></defs>
    <circle class="wave" cx="46" cy="46" r="40"/><g class="disc"><circle cx="46" cy="46" r="36" fill="url(#tick-green)"/><circle cx="46" cy="46" r="35.2" fill="none" stroke="url(#tick-shine)" stroke-width="1.6"/></g>
    <circle class="ring" cx="46" cy="46" r="42" pathLength="100"/><path class="tick" d="M31 47.500 42 58 62 35.500" pathLength="100"/></svg>`);
  return el;
}
const KINDS = ['Fantasy', 'Mystery', 'Sci-fi', 'Romance', 'Classics', 'Business', 'Psychology', 'History', 'Science', 'Biography'];
// Written for this, so that anybody can be timed on it.
const PASSAGE = 'The lighthouse had been empty for eleven years when Ada found the key. It was in the pocket of a coat she had bought for its buttons, wrapped in a page torn from a tide table, and it was warmer than a key should be. She walked out along the wall that evening with the wind behind her. The door opened as though someone had oiled it that morning. Inside there was a table, a chair, and a lamp with its wick already trimmed. On the table lay a notebook, open at a clean page, and beside it a pencil. At the top somebody had written the date in a small, careful hand. It was today\u2019s. Ada sat down, listened to the sea for a while, and began to write.';
const WORDS = PASSAGE.split(/\s+/).length;
const time = minutes => { const m = Math.round(minutes / 5) * 5, hours = Math.floor(m / 60); return [hours && `${hours} hr`, m % 60 && `${m % 60} min`].filter(Boolean).join(' ') || 'a few minutes'; };
const still = matchMedia('(prefers-reduced-motion: reduce)');

// q is what app.js lends: devices(), finder(), themes() and total() are how things stand, prepare() gets the search ready, collect(book) finds a copy
// of a book and gets it, add() is the window for adding files, mail() the one for sending by email, and over() draws the library again.
export function guide(q) {
  let box = null, at = 0, owing = false, link, speed, was, copy, picks, kind, books, ask, timing;
  const open = () => !!box, step = () => STEPS[at];

  async function start() {
    if (box) return;
    sent = []; owing = false;
    at = 0; link = { state: 'ask', email: '', password: '' }; picks = new Map(); kind = 'Popular'; books = [...HITS]; ask = 0; speed = was = 240; copy = true; timing = null;
    box = h('div', { id: 'welcome', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Set up Quire' });
    document.body.append(box); document.querySelector('#app').inert = true;
    await covers(box);
    if (!box) return;
    try { const [s, f] = await Promise.all([api('/api/settings'), api('/api/find/status')]); speed = was = s.speed; copy = s.copy; Object.assign(q.finder(), f); if (!f.needs_login) link = { state: 'done', email: f.saved || '' }; } catch (e) { fail(e); }
    api('/api/explore/recommended').then(r => { const all = popular(r); Promise.all(all.filter(b => !b.colour && b.cover).slice(0, 14).map(b => ready(small(b)))).then(() => { if (box && kind === 'Popular') { books = popular(r); if (step() === 'First books') shelf(); } warm(); }); }, () => {});  // there by the time somebody gets to it
  }
  // With every cover here the first step opens complete. Otherwise its words come first, and the covers all together once they are fetched.
  async function covers(mine) {
    const take = async wait => { HITS = (await api(`/api/welcome${wait}`)).books; await Promise.all(HITS.filter(b => b.here).map(b => ready(local(b)))); };
    await take('').catch(() => {});
    books = [...HITS];
    if (box !== mine) return;
    if (HITS.length && HITS.every(b => b.here)) { box.classList.add('dressed'); return draw(); }
    draw();
    (async () => { await take('?wait=1').catch(() => {}); if (box !== mine) return; if (kind === 'Popular') books = [...HITS, ...(books || []).filter(b => !b.colour)]; dress(); box.classList.add('dressed'); })();
  }
  // Puts the pictures in without touching what somebody is typing.
  function dress() {
    const { art, back } = PAGES[step()](), was = box.querySelector('.scene'), behind = box.querySelector(':scope > :is(.wall, .aura)');
    if (was && art) was.replaceChildren(art);
    behind?.replaceWith(back || aura()); if (step() === 'First books' && kind === 'Popular') shelf();
  }
  const aura = () => h('div', { class: 'aura', 'aria-hidden': 'true' }, HITS.length > 0 && jacket(HITS[[0, 2, 7, 8, 5, 6][at]]));
  // The other kinds of books are fetched while somebody is still on the steps before, with their first covers.
  let warmed = false;
  async function warm() {
    if (warmed) return; warmed = true;
    for (const name of KINDS) { if (!box) return; try { await Promise.all((await api(`/api/explore/theme?name=${encodeURIComponent(name)}`)).books.filter(b => b.cover).slice(0, 13).map(b => ready(small(b)))); } catch { /* fetched when it is asked for */ } }
  }
  const popular = r => { const known = new Set(HITS.map(b => b.title.toLowerCase())); return [...HITS, ...[...r.popular, ...r.picked].filter(b => !known.has(b.title.toLowerCase()))]; };
  async function finish() {
    if (!box) return;
    const el = box; box = null;
    prefs.view.welcomed = true; savePrefs();
    if (speed !== was) api('/api/settings/speed', { method: 'PUT', json: { speed } }).then(q.over, fail);
    document.querySelector('#app').inert = false;
    if (!still.matches) await el.animate([{ opacity: 1 }, { opacity: 0, transform: 'scale(1.03)' }], { duration: 320, easing: 'ease-in', fill: 'forwards' }).finished.catch(() => {});
    el.remove(); q.over();
  }
  function go(by) {
    // Books were picked without a login, so that is asked for now, and what comes after goes on from there.
    if (by > 0 && step() === 'First books' && picks.size && !able()) { owing = true; at = STEPS.indexOf('Z-Library'); return draw(by); }
    if (by > 0 && step() === 'Z-Library' && owing) { owing = false; if (able()) gather([...picks.values()]); at = STEPS.indexOf('Reading speed'); return draw(by); }
    if (by > 0 && step() === 'First books' && picks.size) gather([...picks.values()]);
    owing = false;
    at = Math.max(0, Math.min(STEPS.length - 1, at + by)); draw(by);
  }

  // -- the frame around each step ------------------------------------------------------------------
  function draw(by = 0) {
    const { art, title, text, body, wide, back } = PAGES[step()](), last = at === STEPS.length - 1;
    const page = h('form', { class: `step${wide ? ' wide' : ''}`, onsubmit: e => { e.preventDefault(); forward(); } }, art && h('div', { class: 'scene', 'aria-hidden': 'true' }, art), h('h2', { tabindex: -1 }, title), text && h('p', { class: 'lead' }, text), h('div', { class: 'does' }, body), h('footer', {}));
    box.dataset.step = at;
    if (step() === 'Your e-reader') wait(); else clearTimeout(slow);
    box.replaceChildren(h('header', {}, h('b', {}, h('img', { src: '/static/icon.svg', alt: '', width: 26, height: 26 }), 'Quire'),
      h('ol', { 'aria-label': `Step ${at + 1} of ${STEPS.length}` }, STEPS.map((name, i) => h('li', { 'aria-current': i === at && 'step', class: i < at && 'past' }, h('button', { type: 'button', disabled: i >= at, 'aria-label': name, title: name, onclick: () => go(i - at) })))),
      h('button', { type: 'button', class: 'plain skip', style: last && { visibility: 'hidden' }, onclick: finish }, 'Skip setup')), page, back || aura());
    foot();
    if (by && !still.matches) page.animate([{ opacity: 0, transform: `translateX(${by * 36}px)` }, { opacity: 1, transform: 'none' }], { duration: 420, easing: 'cubic-bezier(.22, 1, .36, 1)' });
    (page.querySelector('[data-first]') || page.querySelector('h2')).focus({ preventScroll: true });
    if (step() === 'First books') shelf();
  }
  // What the button at the bottom says, and whether passing the step over is what it does.
  function foot() {
    const n = picks.size, ready = q.devices().some(d => !d.problem);
    const [label, strong] = { 'Welcome': ['Get started', true], 'Your e-reader': ready ? ['Continue', true] : ['Do this later', false], 'Z-Library': link.state === 'ask' || link.state === 'wrong' ? [owing ? 'Continue without them' : 'Do this later', false] : [owing ? `Get ${plural(n, 'book')}` : 'Continue', true],
      'First books': n ? [`Get ${plural(n, 'book')}`, true] : q.total() ? ['Continue', true] : ['Do this later', false], 'Reading speed': ['Continue', true], 'Ready': ['Open my library', true] }[step()];
    box.querySelector('.step > footer').replaceChildren(...[at > 0 && h('button', { type: 'button', class: 'plain', onclick: () => go(-1) }, 'Back'), h('button', { type: 'button', class: strong ? 'primary' : '', onclick: () => at === STEPS.length - 1 ? finish() : go(1) }, label)].filter(Boolean));
  }
  const forward = () => { if (step() === 'Z-Library' && ['ask', 'wrong'].includes(link.state)) return connect(); if (step() === 'First books') return look(); if (at === STEPS.length - 1) finish(); else go(1); };
  // Something changed elsewhere: an e-reader was plugged in, or the search is ready.
  function changed() {
    if (!box) return;
    if (link.state === 'checking') check();
    if (step() === 'Your e-reader') { box.querySelector('.plugs').replaceWith(plugs()); box.querySelector('.finds').replaceWith(finds()); box.querySelector('.tips').replaceWith(tips()); }
    if (step() === 'First books' && box.querySelector('.own-files')) box.querySelector('.own-files').replaceWith(files());
    foot();
  }

  // -- the e-reader --------------------------------------------------------------------------------
  const plugged = () => q.devices().find(d => !d.problem);
  const plugs = () => h('div', { class: `plugs${plugged() ? ' in' : ''}` }, h('div', { class: 'device' }, slate(), HITS[2] && jacket(HITS[2])), h('i', { class: 'lead-in' }, icon('plug')), h('span', { class: 'ok' }, icon('check')));
  function finds() {
    const d = plugged(), locked = q.devices().find(x => x.problem);
    return h('p', { class: `finds${d ? ' ok' : locked ? ' wrong' : ''}`, role: 'status' }, d ? [icon('check'), `${d.name} is connected`] : locked ? locked.problem : [h('i', { class: 'pulse' }), 'Waiting for a Kindle or Kobo']);
  }

  // What to try, for somebody whose e-reader still hasn't shown up after a while.
  let late = false, slow;
  function wait() { clearTimeout(slow); late = false; slow = setTimeout(() => { late = true; if (box && step() === 'Your e-reader') box.querySelector('.tips').replaceWith(tips()); }, 12000); }
  const tips = () => h('div', { class: 'tips', hidden: !late || q.devices().length > 0 }, h('b', {}, 'Plugged in, but nothing here?'),
    h('ul', {}, ['Unlock it, and leave its screen on.', mac && 'If your Mac asks whether an accessory can connect, choose Allow.', 'Try another port on your computer.', 'Try another cable. Some only charge.'].filter(Boolean).map(s => h('li', {}, s))));

  // -- Z-Library -----------------------------------------------------------------------------------
  // The login is tried with one search, so that somebody hears of a wrong password now and not when they want a book.
  async function connect() {
    const email = box.querySelector('[type=email]'), password = box.querySelector('[type=password]');
    if (!email.reportValidity() || !password.reportValidity()) return;
    link = { state: 'checking', email: email.value }; told();
    try { Object.assign(q.finder(), await api('/api/find/login', { method: 'PUT', json: { email: email.value, password: password.value } })); q.finder().failed = false; await q.prepare(); check(); }
    catch (e) { link = { ...link, state: 'wrong', wrong: e.message }; told(); }
  }
  async function check() {
    const f = q.finder(), mine = link;
    if (mine.state !== 'checking' || mine.asking) return;
    if (f.failed) { link = { ...mine, state: 'wrong', wrong: 'Getting the search ready didn\u2019t work. It needs the internet once.' }; return told(); }
    if (!f.ready || f.needs_login) return;
    mine.asking = true; told();
    let wrong = '';
    try { wrong = (await api('/api/find?q=emma%20jane%20austen')).problems[0]?.message || ''; } catch (e) { wrong = e.message; }
    if (link !== mine) return;
    link = { state: wrong ? 'wrong' : 'done', email: mine.email, wrong }; told();
  }
  const told = () => { if (!box) return; if (step() === 'Z-Library') { box.querySelector('.does').replaceChildren(login()); foot(); if (link.state === 'wrong') box.querySelector('[type=password]')?.focus(); } };
  function login() {
    if (link.state === 'done') return h('p', { class: 'finds ok', role: 'status' }, icon('check'), link.email ? `Connected as ${link.email}` : 'Connected');
    if (link.state === 'checking') return h('div', { class: 'checking', role: 'status' }, h('p', { class: 'finds' }, h('i', { class: 'pulse' }), link.asking ? 'Trying your login' : 'Getting the search ready'), h('p', { class: 'hint' }, 'This takes a minute or so the first time. You can carry on, and it finishes by itself.'));
    return h('div', { class: 'login' }, h('input', { type: 'email', placeholder: 'Email', 'aria-label': 'Email', autocomplete: 'off', required: true, value: link.email, 'data-first': !link.email }), h('input', { type: 'password', placeholder: 'Password', 'aria-label': 'Password', autocomplete: 'off', required: true }),
      link.wrong && h('p', { class: 'error', role: 'alert' }, link.wrong), h('button', { class: 'primary' }, 'Connect'), h('p', { class: 'hint' }, `Your password is kept in ${mac ? 'your Mac\u2019s Keychain' : 'Windows Credential Manager'}.`));
  }

  // -- the first books -----------------------------------------------------------------------------
  const able = () => ['done', 'checking'].includes(link.state);
  const files = () => h('p', { class: 'own-files' }, q.total() > 0 && h('span', { class: 'finds ok' }, icon('check'), `${plural(q.total(), 'book')} in your library`));
  const mine = () => h('button', { type: 'button', class: 'pickable yours', onclick: q.add }, h('span', { class: 'pic' }, icon('plus')), h('b', {}, 'Add your own'), h('small', {}, 'Or drop files here'));
  function shelf() {
    const el = box?.querySelector('.offers');
    if (!el) return;
    const tile = b => h('button', { type: 'button', class: `pickable${picks.has(b.key) ? ' on' : ''}`, 'aria-pressed': String(picks.has(b.key)), 'aria-label': [b.title, b.authors[0]].filter(Boolean).join(', '), onclick: e => {
      if (!picks.has(b.key) && picks.size >= MOST) return toast(`That\u2019s ${MOST} to start with. You can get more in Discover.`);
      if (!picks.delete(b.key)) picks.set(b.key, b);
      e.currentTarget.classList.toggle('on', picks.has(b.key)); e.currentTarget.setAttribute('aria-pressed', String(picks.has(b.key))); foot();
    } }, h('span', { class: 'pic' }, b.colour ? jacket(b) : found(b)), h('b', {}, b.title), h('small', {}, b.authors[0] || ''));
    const ghost = () => h('div', { class: 'pickable ghost' }, h('span', { class: 'pic' }), h('i'), h('i'));
    // Those picked already stay in front, whatever is searched for next.
    const all = books && [...picks.values(), ...books.filter(b => !picks.has(b.key))].filter(b => !b.owned || picks.has(b.key)).slice(0, 35);
    el.setAttribute('aria-busy', String(!books));
    el.replaceChildren(...(!all ? Array.from({ length: 12 }, ghost) : all.length ? [mine(), ...all.map(tile)] : [mine(), h('p', { class: 'hint' }, 'Nothing found. Try fewer words, or pick a kind of book.')]));
    for (const b of box.querySelectorAll('.kinds button')) b.setAttribute('aria-pressed', String(b.textContent === kind));
  }
  async function bring(name, load) {
    const mine = ++ask; kind = name; books = null; shelf();
    let got; try { got = await load(); await Promise.race([Promise.all(got.filter(b => b.cover && !b.colour).slice(0, 13).map(b => ready(small(b)))), new Promise(r => setTimeout(r, 2500))]); } catch (e) { got = []; if (mine === ask) fail(e); }
    if (mine !== ask) return;
    books = got; shelf();
  }
  const pick = name => { const i = box.querySelector('.wanted input'); if (i) i.value = ''; bring(name, () => name === 'Popular' ? api('/api/explore/recommended').then(popular, () => HITS) : api(`/api/explore/theme?name=${encodeURIComponent(name)}`).then(r => r.books)); };
  let pause;
  function look() { clearTimeout(pause); const text = box.querySelector('.wanted input')?.value.trim(); if (!text) return; bring('', () => api(`/api/explore?q=${encodeURIComponent(text)}&quick=1`).then(r => r.books)); }
  // One after another, once the search is ready. It goes on after the guide is closed.
  async function gather(chosen) {
    const missed = []; picks = new Map(); sent = [...sent, ...chosen];
    for (const b of chosen) {
      for (let i = 0; i < 900 && !(q.finder().ready && !q.finder().needs_login) && !q.finder().failed; i++) await new Promise(r => setTimeout(r, 700));
      try { await q.collect(b); } catch { missed.push(b.title); }
    }
    if (missed.length) toast(`${plural(missed.length, 'book')} couldn\u2019t be found or downloaded. You can try again in Discover.`, { list: missed, sticky: true });
  }
  let sent = [];

  // -- how fast they read --------------------------------------------------------------------------
  function pace() {
    const el = h('div', { class: 'pace' });
    const put = () => {
      if (timing) {
        const done = () => { const taken = (performance.now() - timing) / 60000; timing = null; speed = Math.min(600, Math.max(100, Math.round(WORDS / taken / 10) * 10)); put(); el.querySelector('input').focus(); };
        return el.replaceChildren(h('p', { class: 'passage' }, PASSAGE), h('button', { type: 'button', class: 'primary', onclick: done }, 'I\u2019ve read it'));
      }
      const number = h('b', {}, String(speed)), means = TIMED.filter(() => HITS.length).map(([n, pages]) => { const b = HITS[n]; const says = h('b', {}); return { pages, says, el: h('div', {}, jacket(b), says) }; }), slider = h('input', { type: 'range', min: 100, max: 600, step: 10, value: speed, 'aria-label': 'Words a minute', oninput: () => { speed = +slider.value; say(); } });
      const say = () => { number.textContent = speed; for (const m of means) m.says.textContent = time(m.pages * 275 / speed); slider.style.setProperty('--at', `${(speed - 100) / 5}%`); };
      el.replaceChildren(h('p', { class: 'number' }, number, h('span', {}, 'words a minute')), slider, h('div', { class: 'times' }, means.map(m => m.el)), h('button', { type: 'button', onclick: () => { timing = performance.now(); put(); el.querySelector('button').focus(); } }, 'Time me on a short text'));
      say();
    };
    timing = null; put();
    return el;
  }

  const fan = (all, more) => h('div', { class: 'fan' }, all.filter(Boolean).slice(0, 5).map((b, i, five) => h('span', { style: { '--i': i - (five.length - 1) / 2 } }, jacket(b))), more);
  // Rows of covers that drift past each other.
  const wall = () => h('div', { class: 'wall', 'aria-hidden': 'true' }, h('div', {}, [0, 7, 14].map((from, i) => { const row = HITS.slice(from, from + 7); return h('div', { class: i % 2 ? 'other' : '' }, [...row, ...row, ...row, ...row].map(b => jacket(b))); })));
  // A search box that types the titles of the books behind it.
  function seeker(some) {
    const all = some.filter(Boolean);
    if (!all.length) return null;
    const said = h('span', {}), el = h('div', { class: 'seeker' }, fan(all), h('div', { class: 'typed' }, icon('search'), said));
    let n = 0, letters = 0;
    const type = () => { if (!el.isConnected && letters) return; const title = all[n % all.length].title; letters++; said.textContent = title.slice(0, letters); if (letters > title.length + 24) { letters = 1; n++; } setTimeout(type, 75); };
    if (still.matches) said.textContent = all[2].title; else setTimeout(type, 500);
    return el;
  }
  const PAGES = {
    'Welcome': () => ({ back: wall(), title: 'All your books in one place', text: 'Find them, read them here, or send them to your e-reader. Setting up takes about two minutes, and you can skip anything.' }),
    'Your e-reader': () => ({ art: plugs(), title: 'Plug in your Kindle or Kobo', text: 'Quire finds your books and brings them over.',
      body: [finds(), tips(), h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: copy, onchange: async e => { const c = e.currentTarget; try { await api('/api/settings/copy', { method: 'PUT', json: { on: c.checked } }); copy = c.checked; } catch (x) { c.checked = !c.checked; fail(x); } } }), 'Copy the books on it into Quire'), h('button', { type: 'button', class: 'link', onclick: q.mail }, 'No cable? Send books by email')] }),
    'Z-Library': () => ({ art: seeker(owing ? [...picks.values()].slice(0, 5) : [HITS[4], HITS[2], HITS[1], HITS[8], HITS[10]]), title: owing ? `Connect Z-Library to get your ${plural(picks.size, 'book')}` : 'Connect Z-Library', text: 'It\u2019s where Quire gets the books you find. Use the login you have there.', body: login() }),
    'First books': () => ({ wide: true, title: 'Find your first books', text: 'Search for any book or tap a few favourites, and Quire gets them for you.',
      body: [h('label', { class: 'wanted' }, icon('search'), h('input', { type: 'search', placeholder: 'Search by title, author or topic', 'aria-label': 'Search for books', autocomplete: 'off', spellcheck: 'false', 'data-first': true, oninput: e => { clearTimeout(pause); if (e.target.value.trim().length > 2) pause = setTimeout(look, 350); else if (!e.target.value.trim()) pick('Popular'); } })),
        h('div', { class: 'kinds', role: 'group', 'aria-label': 'Kinds of books' }, ['Popular', ...KINDS.filter(k => !q.themes().length || q.themes().includes(k))].map(k => h('button', { type: 'button', onclick: () => pick(k) }, k))), h('div', { class: 'offers' }), files()] }),
    'Reading speed': () => ({ title: 'How fast do you read?', text: 'Quire uses this to tell you how long a book or a chapter will take. Most people read about 240 words a minute.', body: pace() }),
    'Ready': () => { const d = plugged(), lines = [[d, d ? `${d.name} is connected` : 'Plug in your e-reader whenever you like'], [able(), able() ? 'Z-Library is connected' : 'Z-Library can be added in Settings'], [sent.length || q.total(), sent.length ? `${plural(sent.length, 'book')} on the way to your library` : q.total() ? `${plural(q.total(), 'book')} in your library` : 'Drop books on the window to add them'], [true, `Reading times use ${speed} words a minute`]];
      const shown = (sent.length > 2 ? sent : [HITS[3], HITS[7], HITS[0], HITS[11], HITS[6]]).filter(Boolean).slice(0, 5), art = fan(shown, tick());
      art.prepend(h('div', { class: 'halo' }, shown.map((b, i) => h('span', { style: { '--i': i - (shown.length - 1) / 2 } }, jacket(b)))));
      return { art, title: 'You\u2019re all set', body: h('ul', { class: 'sum' }, lines.map(([yes, text], n) => h('li', { class: yes ? 'ok' : '', style: { '--n': n } }, icon(yes ? 'check' : 'circle'), text))) }; },
  };
  return { start, open, changed };
}
