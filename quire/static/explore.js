// Discover: looking for a book to read, in Open Library. Z-Library is only asked once somebody wants a book they found here.
import { closeup, fetchPicture } from './closeup.js';
import { api, coverOf as bookCover, fail, h, icon, plain, plural, sideways, size, toast } from './ui.js';
import { vitals } from './vitals.js';

const LINK = { target: '_blank', rel: 'noopener noreferrer' };
const LOST = 'The description couldn\u2019t be loaded. Open the book again to retry.';
const count = n => n.toLocaleString();
const said = b => `${b.rating} out of 5, from ${count(b.rated)} ${b.rated === 1 ? 'reader' : 'readers'} on Open Library`;
const stars = b => b.rating && h('span', { class: 'rated', title: said(b) }, icon('star'), b.rating.toFixed(1), h('i', {}, count(b.rated)));
const sharp = new Set();  // the large covers that have arrived
// A large cover starts as the small one, which is on the page already, so there is no gap while it is fetched.
const numbered = b => /\/id\/(\d+)-/.exec(b.cover || '')?.[1];
export function coverOf(b, large) {
  const none = () => h('div', { class: 'cloth blank' }, h('span', {}, b.title.slice(0, 80)), h('i', {}, (b.authors[0] || '').slice(0, 40)));
  if (!b.cover) return none();
  const id = numbered(b), big = `/covers/${id}-L.jpg`, far = b.cover.replace('-L.jpg', '-M.jpg');  // a cover that was fetched before is on this computer
  const el = h('img', { class: 'cover', src: large && sharp.has(id) ? big : b.near ? `/covers/${id}-M.jpg` : far, alt: '', loading: large ? 'eager' : 'lazy', decoding: 'async', draggable: 'false' });
  let again = b.near;
  el.addEventListener('error', () => { if (again) { again = false; el.src = far; } else el.replaceWith(none()); });
  if (large && id && !sharp.has(id)) fetchPicture(`/api/explore/cover/${id}`).then(() => { sharp.add(id); el.src = big; }, () => {});
  return el;
}

// On its own page a cover can be looked at closely. That one comes by way of Quire, because a page can't copy a picture from another site.
function lift(b, cover) {
  const id = numbered(b);
  if (!id) return cover;
  const src = `/api/explore/cover/${id}`;
  fetchPicture(src).catch(() => {});  // so that it is there when it is wanted
  return h('button', { class: 'lift', 'aria-label': `Look at the cover of ${b.title}`, title: 'Look at the cover', onclick: e => closeup(e.currentTarget.querySelector('img'), src, b.title) }, cover);
}

// How well a copy fits the book that was wanted, or 0 for another book. One file is as good as the next, but an EPUB is easiest to work with.
const words = s => ` ${s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim()} `;
const short = title => title.split(/[:(]/)[0].trim() || title;
const speaks = new Intl.DisplayNames(['en'], { type: 'language' }).of(navigator.language.split('-')[0])?.toLowerCase();
function fits(b, f) {
  const want = words(short(b.title)), has = words(f.title), name = words(b.authors[0] || '').trim().split(' ').at(-1), who = words(f.authors.join(' '));
  if (!has.includes(want) && !(want.includes(words(short(f.title))) && has.trim().length > 3)) return 0;
  if (name && who.trim() && !who.includes(` ${name} `)) return 0;
  return 10 + 2 * (words(short(f.title)) === want) + 2 * (who.trim() !== '') + ({ epub: 3, azw3: 2, mobi: 1, pdf: -1 }[f.format] || 0) + 3 * (f.language.toLowerCase() === speaks) - 6 * /\b(summary|workbook|study guide|analysis|companion)\b/i.test(f.title);
}

// q is what app.js lends: hunt(book) opens the search of Z-Library itself. finder() is how far its setup is, prepare() starts that,
// setUp() tries it again, login() asks for the login and get(copy, send, then) downloads one. own(id) shows one that is in the library already, show(book)
// opens the panel at the side and deeper(full) the book's page, and tag(theme) is a theme's colour.
export function explorer(q) {
  // mix: the themes that were shuffled up, one: only a single theme is open, was: what to go back to from it, sift: the filters
  // by: the author whose books alone are wanted, for as long as that name is what is searched for
  const S = { text: '', by: '', results: null, busy: false, wrong: '', ideas: null, mix: null, one: false, was: null, sift: { order: '', theme: '', kind: '', length: '', age: '', stars: 0, new: false } };
  const known = new Map(), learning = new Set(), lost = new Set();  // what each book is about, and those being asked for
  const copies = new Map();  // what Z-Library has of each book that was asked for
  let asked = 0;
  // A search asks twice at once: the quick answer has the same books, and the full one puts better titles and covers on them.
  const searches = new Map();
  // The filters, as the server wants them. A page takes about a minute, by the person's own reading speed.
  const sifted = () => Object.values(S.sift).some(Boolean), year = new Date().getFullYear();
  function sieve() {
    const { order, theme, kind, length, age, stars } = S.sift, [from, to] = { short: [0, 3], medium: [3, 8], long: [8, 0] }[length] || [0, 0], pages = hours => Math.round(hours * 60 * q.speed() / 275);
    const [since, until] = { new: [year - 4, 0], modern: [2000, 0], old: [0, 1999] }[age] || [0, 0];
    return Object.entries({ order, theme, kind, stars, shortest: pages(from), longest: pages(to), since, until }).filter(([, v]) => v);
  }
  const liked = b => ((b.rating || 0) * b.rated + 148) / (b.rated + 40), ORDERS = { rating: (a, b) => liked(b) - liked(a), read: (a, b) => b.read + b.wanted - a.read - a.wanted, new: (a, b) => (b.year || 0) - (a.year || 0) };
  // Typing already searches. What Quire has come across before is there at once, and the rest follows once somebody stops for a moment.
  let pause;
  function typing(text) { clearTimeout(pause); const say = text.trim(); if (say === S.text) return; if (!say) return void search(''); if (say.length > 2) pause = setTimeout(() => search(say, 300), 90); }
  async function search(text, rest = 0) {
    const mine = ++asked, over = () => mine !== asked, sieved = sieve(), so = sifted(); clearTimeout(pause);
    text = text.trim();
    const who = text && S.by === text ? '&by=1' : '';
    const like = S.busy && S.results && rest ? S.results : null;  // while somebody types, the last books stay until there are others
    Object.assign(S, { text, results: like, busy: !!text || so, wrong: '', mix: null, one: false, was: null });
    if (!S.busy) return q.redraw();
    if (!like) q.redraw();
    const ask = new URLSearchParams([['q', text], ...(who ? [['by', '1']] : []), ...sieved]), key = String(ask), order = ORDERS[S.sift.order] || (!text && ORDERS.rating);
    const found = {}, put = (kind, books) => {
      if (over()) return;
      found[kind] = books;
      // The better known title and cover count, and what is on the page already stays where it is.
      const best = new Map([...found.known || [], ...found.quick || [], ...found.full || []].map(b => [b.key, b])), real = found.full || found.quick;
      const shown = (found.shown || found.known || []).map(b => b.key).filter(k => best.has(k)), rest = (real || []).map(b => b.key).filter(k => !shown.includes(k));
      S.results = [...shown, ...rest].map(k => best.get(k)); if (order) S.results.sort(order);
      found.shown = S.results; learn(S.results.slice(0, 40)); q.redraw();
    };
    const before = api(`/api/explore/known?${ask}`).then(({ books }) => { if (books.length || rest) put('known', books); }, () => {});
    if (rest) { await before; await new Promise(r => setTimeout(r, rest)); if (over()) return; }
    const kept = url => { if (!searches.has(url)) { const got = api(url).then(x => x.books); got.catch(() => searches.delete(url)); searches.set(url, got); if (searches.size > 60) searches.delete(searches.keys().next().value); } return searches.get(url); };
    const parts = so ? [['full', kept(`/api/explore/browse?${key}`)]] : [['quick', kept(`/api/explore?q=${encodeURIComponent(text)}${who}&quick=1`)], ['full', kept(`/api/explore?q=${encodeURIComponent(text)}${who}`)]];
    const all = await Promise.allSettled(parts.map(([kind, got]) => got.then(books => { if (kind === 'full') S.busy = over() ? S.busy : false; put(kind, books); })));
    if (over()) return;
    S.busy = false;
    if (all.every(x => x.status === 'rejected') && !S.results?.length) S.wrong = all[0].reason.message;
    q.redraw();
  }
  function sift(change) { Object.assign(S.sift, change); return search(S.text); }
  // What the books on the page are about, fetched together before anybody opens one.
  async function learn(books) {
    const keys = books.map(b => b.key).filter(k => !known.has(k) && !learning.has(k)).slice(0, 60);
    if (!keys.length) return;
    for (const k of keys) learning.add(k);
    let got = {}, failed = false;
    try { got = await api(`/api/explore/details?keys=${encodeURIComponent(keys.join(','))}`); } catch { failed = true; }
    for (const k of keys) { learning.delete(k); if (!failed) { lost.delete(k); known.set(k, got[k] || ''); } else if (books.length === 1) lost.add(k); }
    const open = q.current();
    if (open && keys.includes(open.key)) q.drawn(open);
  }
  // Three kinds of books at a time, none of them again until all have been shown. The next three are fetched ahead, so they are there at once.
  const mixed = all => { const a = [...all]; for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };
  const shown = new Set(), shelves = new Map();
  let next = [];
  function fetched(theme) {
    if (!shelves.has(theme)) { const got = api(`/api/explore/theme?name=${encodeURIComponent(theme)}`).then(x => x.books); got.catch(() => shelves.delete(theme)); shelves.set(theme, got); }
    return shelves.get(theme);
  }
  function deal() {
    if (!shown.size) for (const t of S.ideas?.themes || []) shown.add(t);  // those are on the page already
    let left = q.themes().filter(t => !shown.has(t));
    if (left.length < 3) { shown.clear(); left = q.themes().filter(t => !S.mix?.some(m => m.theme === t)); }
    const three = mixed(left).slice(0, 3);
    for (const t of three) shown.add(t);
    return three;
  }
  function shuffle() {
    const mine = ++asked, three = next.length ? next : deal();
    next = [];
    const mix = three.map(theme => ({ theme, books: null, wrong: '' }));
    Object.assign(S, { text: '', results: null, busy: false, wrong: '', mix, one: false, was: null }); q.redraw();
    for (const m of mix) fill(m, mixed).then(() => {
      if (mine === asked && mix.every(x => x.books) && !mix.some(x => x.wrong)) { next = deal(); for (const t of next) fetched(t).catch(() => {}); }
    });
  }
  const fill = (m, order = x => x) => fetched(m.theme).then(books => { m.books = order(books.slice(0, 40)); m.fresh = true; learn(m.books.slice(0, 18)); }, e => { m.books = []; m.wrong = e.message; }).then(() => { if (S.mix?.includes(m)) q.redraw(); });
  // Every book of one theme, on a page of its own.
  async function only(theme) {
    q.close(); await q.visit();
    const m = S.mix?.find(x => x.theme === theme && x.books) || { theme, books: null, wrong: '' };
    asked++; clearTimeout(pause);
    Object.assign(S, { was: { mix: S.mix, one: S.one, was: S.was, text: S.text, results: S.results }, mix: [m], one: true, text: '', results: null, busy: false, wrong: '' }); q.redraw(true);
    if (!m.books) fill(m);
  }
  function back() { if (!S.was) { Object.assign(S.sift, { order: '', theme: '', kind: '', length: '', age: '', stars: 0, new: false }); return search(''); } Object.assign(S, S.was); q.redraw(); }
  async function suggest() {
    S.ideas = { busy: true };
    try { S.ideas = await api('/api/explore/recommended'); learn([...S.ideas.picked, ...S.ideas.popular]); } catch { S.ideas = { failed: true }; }
    q.redraw();
  }

  // Getting a book, without leaving it. What it waits for, a login or the setup, is asked for in the same place, and then it goes on by itself.
  // The search for a copy starts once somebody stays with a book for a moment, so it is there when they ask. Nothing is said about it until then.
  function ahead(b) {
    setTimeout(() => {
      const f = q.finder();
      if (q.current() !== b || b.owned || copies.has(b.key) || !f.ready || f.needs_login) return;
      const c = { book: b, quiet: true }; copies.set(b.key, c); look(c);
    }, 500);
  }
  function want(b) {
    const c = copies.get(b.key);
    if (c?.quiet && !c.problem) { c.quiet = false; return q.drawn(b); }
    copies.set(b.key, { waiting: true, book: b }); q.drawn(b); q.prepare().catch(e => { copies.delete(b.key); fail(e); q.drawn(b); });
  }
  function step() {
    const f = q.finder();
    for (const c of copies.values()) if (c.waiting) { if (f.ready && !f.needs_login) look(c); q.drawn(c.book); }
  }
  async function look(c) {
    const tell = () => { if (!c.quiet) q.drawn(c.book); };
    const b = c.book, ask = async text => { const { results, problems } = await api(`/api/find?q=${encodeURIComponent(text)}`); c.problem = problems[0]; return results.map(f => [fits(b, f), f]).filter(([n]) => n > 0).sort((x, y) => y[0] - x[0] || (y[1].rating || 0) - (x[1].rating || 0)).map(([, f]) => f); };
    c.waiting = false; c.busy = true;
    try {
      c.found = await ask([short(b.title), b.authors[0]].filter(Boolean).join(' '));
      if (!c.found.length && !c.problem && b.authors[0]) c.found = await ask(short(b.title));  // the author may be written in another way
    } catch (e) { c.problem = { message: e.message }; }
    c.busy = false; c.pick = c.found?.[0]; tell();
  }
  // The best copy of a book, straight into the library.
  async function collect(b) {
    const c = { book: b, quiet: true }; copies.set(b.key, c); await look(c); copies.delete(b.key);
    if (!c.pick) throw new Error(c.problem?.message || 'No copy was found.');
    const id = await new Promise(done => q.get(c.pick, false, done, numbered(b)));
    if (!id) throw new Error('The download didn\u2019t work.');
    b.owned = id;
    return id;
  }
  // Several books, one after another, once the search is ready. It goes on while somebody does other things. login: asks for the login if that is what is missing.
  async function gather(books, then = () => {}, login) {
    const missed = [], waits = () => !(q.finder().ready && !q.finder().needs_login) && !q.finder().failed;
    for (const b of books) {
      for (let i = 0; i < 900 && waits(); i++) { if (login && q.finder().ready) { login(); login = null; } await new Promise(r => setTimeout(r, 700)); }
      try { await then(await collect(b)); } catch { missed.push(b.title); }
    }
    if (missed.length) toast(`${plural(missed.length, 'book')} couldn\u2019t be found or downloaded. You can try again in Discover.`, { list: missed, sticky: true });
  }
  function getting(b) {
    const c = copies.get(b.key), f = q.finder(), again = () => want(b), say = (text, ...more) => h('div', { class: 'copies' }, h('p', {}, text), more);
    const kind = f => [f.format.toUpperCase(), f.language, f.size > 0 && size(f.size)].filter(Boolean).join(', ');
    if (!c || c.quiet) return h('button', { class: 'primary', onclick: again }, 'Get this book');
    if (c.waiting) return f.needs_login ? say('Books come from Z-Library. Add your login there once, and this carries on by itself.', h('button', { class: 'primary', onclick: q.login }, 'Add login'))
      : f.failed ? say('Getting the search ready didn\u2019t work. It needs the internet once.', h('button', { class: 'primary', onclick: q.setUp }, 'Try again'))
        : f.ready === false ? say('Getting the search ready. This happens once and takes a few minutes. You can look around meanwhile.') : say('Looking for a copy\u2026');
    if (c.busy) return say('Looking for a copy\u2026');
    if (c.problem) return say(c.problem.message, c.problem.setup ? h('button', { onclick: () => { c.waiting = true; c.problem = null; q.setUp(); } }, 'Set it up again') : h('button', { class: 'primary', onclick: again }, 'Try again'), /sign in|login/.test(c.problem.message) && h('button', { onclick: q.login }, 'Change login'));
    if (!c.pick) return say('Z-Library has no copy of this book that fits.', h('button', { onclick: () => q.hunt(b) }, 'Search it yourself'));
    const get = send => { c.getting = true; q.drawn(b); q.get(c.pick, send, id => { c.getting = false; if (id) { b.owned = id; copies.delete(b.key); q.redraw(); } q.drawn(b); }, numbered(b)); };
    const others = c.found.filter(x => x !== c.pick);
    return h('div', { class: 'copies' }, h('div', { class: 'copy' }, h('b', {}, kind(c.pick)), h('small', {}, [c.pick.title, c.pick.authors.join(', ')].filter(Boolean).join(', '))),
      h('div', { class: 'two' }, h('button', { disabled: c.getting, onclick: () => get(false) }, c.getting ? 'Getting it\u2026' : 'Get'), h('button', { class: 'primary', disabled: c.getting, onclick: () => get(true) }, 'Get and send')),
      others.length > 0 && h('details', { open: c.more, ontoggle: e => { c.more = e.target.open; } }, h('summary', {}, others.length === 1 ? '1 other copy' : `${others.length} other copies`),
        others.slice(0, 12).map(x => h('button', { class: 'other', disabled: c.getting, title: `Take this one instead: ${x.title}`, onclick: () => { c.pick = x; c.more = false; q.drawn(b); } }, h('span', {}, x.title), h('small', {}, kind(x))))));
  }

  // How a book begins, a row of figures, what it is about, the books it would stand beside, and more like it.
  let drew = null;
  const unfolded = new Set(), beside = new Map();
  function kept(map, key, load, again) {  // what is there, or undefined until it has been fetched
    if (!map.has(key)) { map.set(key, undefined); load().then(x => map.set(key, x), () => map.set(key, [])).then(again); }
    return map.get(key);
  }
  const alike = new Map(), nothing = () => h('p', { class: 'hint nothing' }, 'No description was found for this book. Goodreads may have one.');
  const waiting = () => h('div', { class: 'about-book lines', 'aria-hidden': 'true' }, h('i'), h('i'), h('i'));
  function told(b, about, full, again, source) {
    const long = !full && about.length >= 340, open = !long || unfolded.has(b.key);
    return h('div', { class: 'about-book' }, h('p', { class: `about${open ? '' : ' folded'}` }, about), long && h('button', { class: 'link', 'aria-expanded': String(open), onclick: () => { unfolded[open ? 'delete' : 'add'](b.key); again(); } }, open ? 'Hide' : 'Read more'), source && open && h('small', { class: 'source' }, `From ${source}`));
  }
  // Open Library is written by volunteers and says nothing of many books. Somewhere else may, and is asked once a book is open.
  const elsewhereToo = new Map();
  function backup(b) {
    if (elsewhereToo.has(b.key)) return;
    elsewhereToo.set(b.key, null);
    const p = new URLSearchParams({ title: b.title }); for (const a of b.authors) p.append('author', a);
    api(`/api/explore/blurb?${p}`).then(r => elsewhereToo.set(b.key, r), () => { elsewhereToo.delete(b.key); lost.add(b.key); }).then(() => { if (q.current() === b) q.drawn(b); });
  }
  // What goes with a book, whether it is one to find or one in the library: how it begins, its neighbours, more like it, and what readers gave it.
  function around(b, full, again) {
    const themes = b.themes || [], near = themes.length ? kept(beside, themes.join(), () => api(`/api/explore/near?themes=${encodeURIComponent(themes.join(','))}`).then(x => x.books), again)?.filter(x => x.id !== b.id) : [];
    const like = themes.length ? kept(alike, themes[0], () => fetched(themes[0]), again) : [], more = like?.filter(x => x.key !== b.key && x.title !== b.title && (x.owned || 0) !== b.id).slice(0, full ? 18 : 12);
    if (more?.length) learn(more);
    const row = (title, books, on) => h('section', { class: 'row-of-books' }, h('h3', {}, on ? h('button', { class: 'onward', title: `See every ${on} book in Discover`, onclick: () => only(on) }, title, h('i', { 'aria-hidden': 'true' })) : title),
      sideways(h('div', {}, books, on && books.length > 5 && h('button', { class: 'all-of-it', onclick: () => only(on) }, h('i', { 'aria-hidden': 'true' }), h('span', {}, 'See all'))))), all = (b.stars || []).reduce((a, n) => a + n, 0);
    const note = (el, x) => { carried.set(el, x); return el; };
    return {
      opening: b.first && h('blockquote', { class: 'opening' }, h('p', {}, b.first)),
      shelf: near?.length > 0 && row('Next to these on your shelf', near.map(x => note(h('button', { title: x.title, 'aria-label': `Open ${x.title}`, onclick: () => q.own(x.id) }, bookCover(x)), { owned: x.id }))),
      others: more?.length > 0 && row(`More in ${themes[0]}`, more.map(x => note(h('button', { title: x.title, 'aria-label': x.title, onclick: () => q.show(x) }, coverOf(x)), x)), themes[0]) || themes.length > 0 && !like && h('section', { class: 'row-of-books', 'aria-hidden': 'true' }, h('h3', {}, `More in ${themes[0]}`), h('div', {}, Array.from({ length: 6 }, (_, i) => h('span', { class: 'ghost', style: { '--i': i } }, h('span', { class: 'pic' }))))),
      bars: all > 0 && [h('h3', {}, 'What readers gave it'), h('div', { class: 'score', role: 'img', 'aria-label': said(b) }, b.stars.map((n, i) => h('div', { title: `${count(n)} gave it ${5 - i}` }, h('i', {}, 5 - i), h('span', {}, h('span', { style: { width: `${100 * n / all}%` } })), h('small', {}, count(n)))))],
      out: h('a', { class: 'outside', href: goodreads(b), ...LINK }, 'Read reviews on Goodreads'),
    };
  }
  const goodreads = b => `https://www.goodreads.com/search?q=${encodeURIComponent([b.title, b.authors[0]].filter(Boolean).join(' '))}`;
  const carried = new WeakMap(), bookAt = el => { const on = el.closest?.('.pickable, .row-of-books button'); return on ? { b: carried.get(on), el: on } : el.closest?.('#detail .front') && q.current() ? { b: q.current(), el: null } : null; };
  // The panel at the side, or the book's own page, laid out as they are for a book in the library.
  function draw(box, b, full) {
    if (drew !== b) { unfolded.clear(); drew = b; lost.delete(b.key); ahead(b); }
    if (!known.has(b.key) && !lost.has(b.key)) learn([b]);
    const cover = coverOf(b, true), listed = plain(known.get(b.key) || ''), other = elsewhereToo.get(b.key), about = listed || plain(other?.about || ''), again = () => { if (q.current() === b) q.drawn(b); }, { opening, shelf, others, bars, out } = around(b, full, again);
    if (known.has(b.key) && !listed && !lost.has(b.key)) backup(b);
    const bar = h('div', { class: 'top' }, full && h('button', { class: 'goback', onclick: () => q.deeper(false) }, icon('back'), 'Back')), back = h('div', { class: 'back', 'aria-hidden': 'true' }, coverOf(b)),
      front = h('div', { class: 'front' }, full ? lift(b, cover) : h('button', { class: 'deeper', 'aria-label': `Open the page for ${b.title}`, title: 'Open its page', onclick: () => q.deeper(true) }, cover)),
      who = h('div', { class: 'who' }, h('h2', {}, b.title), b.subtitle && h('p', { class: 'sub' }, b.subtitle), h('p', { class: 'by' }, b.authors.join(', ') || 'Unknown author')),
      figures = vitals({ ...b, minutes: b.pages && b.pages * 275 / q.speed() }),
      actions = h('div', { class: 'main-actions wide' }, b.owned ? h('button', { class: 'primary', onclick: () => q.own(b.owned) }, 'Open in your library') : getting(b)),
      text = about ? told(b, about, full, again, !listed && other?.source) : lost.has(b.key) ? h('p', { class: 'hint nothing' }, LOST) : !known.has(b.key) || !other ? waiting() : !b.first && nothing(),
      kinds = b.themes.length > 0 && h('div', { class: 'under' }, h('div', { class: 'filed' }, sideways(h('div', { class: 'strip' }, b.themes.map(t => h('button', { class: 'theme', style: q.tint(t) || {}, title: `Find more books about ${t}`, onclick: () => only(t) }, icon('tag'), t))))));
    box.replaceChildren(...(full ? [bar, back, h('div', { class: 'spread' }, h('div', { class: 'side' }, front, actions, figures, bars, out), h('div', { class: 'main' }, who, kinds, opening, text, shelf, others))]
      : [bar, h('div', { class: 'hero' }, back, front, who), opening, figures, actions, text, kinds, shelf, others, out]).filter(Boolean));
  }

  const card = b => { const el = tile(b); carried.set(el, b); return el; };
  const tile = b => h('button', { class: 'pickable', 'data-key': b.key, 'aria-label': [b.title, b.authors[0], b.rating && `rated ${b.rating}`].filter(Boolean).join(', '), onclick: () => q.show(b) },
    h('span', { class: 'pic' }, coverOf(b), b.owned && h('span', { class: 'mine' }, 'In your library')), h('b', { title: b.title }, b.title), h('small', {}, [b.authors[0] || 'Unknown author', b.year].filter(Boolean).join(', ')), stars(b) || h('span', { class: 'rated' }, h('i', {}, 'No ratings yet')));
  const grid = (books, fresh) => h('div', { class: `explore${fresh ? ' arriving' : ''}` }, books.filter(b => !S.sift.new || !b.owned).map((b, i) => { const el = card(b); if (fresh) el.style.setProperty('--i', i); return el; }));
  const empty = (title, text, ...more) => h('div', { class: 'empty' }, h('h2', {}, title), h('p', {}, text), more.length > 0 && h('div', { class: 'row-of' }, more));
  const elsewhere = () => h('button', { onclick: () => q.hunt({ title: S.text, authors: [] }) }, `Search Z-Library for \u201c${S.text.slice(0, 40)}\u201d`);
  // Only whole rows, so that none ends halfway.
  const across = () => Math.max(2, Math.floor((q.width() + 22) / 160));
  const whole = books => { const n = across(); return books.length > n ? books.slice(0, books.length - books.length % n) : books; };
  const shelf = (title, why, books) => books.length > 0 && h('section', { class: 'picks' }, h('header', {}, h('h2', {}, title), h('p', { class: 'hint' }, why)), grid(whole(books)));
  // While books are fetched: their shapes, with a wave going through them.
  const ghost = (i, tint) => h('span', { class: 'pickable ghost', style: { '--i': i, ...tint } }, h('span', { class: 'pic' }), h('b', {}, '\u00a0'), h('small', {}, '\u00a0'), h('span', { class: 'rated' }, '\u00a0'));
  const ghosts = (n, tint) => h('div', { class: 'explore', 'aria-hidden': 'true' }, Array.from({ length: n }, (_, i) => ghost(i, tint)));
  const coming = (title, why, rows = 1) => h('section', { class: 'picks', 'aria-busy': 'true' }, h('header', {}, h('h2', {}, title), h('p', { class: 'hint' }, why)), ghosts(across() * rows));
  function shuffled(m) {
    const n = across() * (across() < 4 ? 2 : 1), books = m.books, fresh = m.fresh; if (books) m.fresh = false;
    return h('section', { class: 'picks', 'aria-label': m.theme, 'aria-busy': String(!books) }, h('header', { class: 'kind' }, h('h2', {}, S.one || !(books?.length > n) ? m.theme : h('button', { class: 'onward', title: `See every ${m.theme} book`, onclick: () => only(m.theme) }, m.theme, h('i', { 'aria-hidden': 'true' }))), !S.one && books?.length > n && h('button', { class: 'plain', onclick: () => only(m.theme) }, 'See more')),
      !books ? ghosts(S.one ? n * 3 : n, q.tint(m.theme)) : books.length ? grid(S.one ? books : books.slice(0, n), fresh) : h('p', { class: 'hint' }, m.wrong || 'Nothing new here.'));
  }
  function front() {
    const i = S.ideas;
    if (!i) suggest();
    if (!i || i.busy) return [coming('Recommended for you', 'Finding books for you. This takes a few seconds the first time.', 2), coming('Popular this week', 'What the most people looked at on Open Library.')];
    if (i.failed || !(i.picked.length + i.popular.length)) return empty('Find your next book', 'Search by title, author or topic. You\u2019ll see what each book is about and what readers gave it.', i.failed && h('button', { onclick: () => { suggest(); q.redraw(); } }, 'Show recommendations'));
    return [shelf('Recommended for you', `Well-rated books on what you read: ${i.themes.join(', ')}.`, i.picked), shelf('Popular this week', 'What the most people looked at on Open Library.', i.popular)].filter(Boolean);
  }
  const none = () => sifted() ? empty('No books like that', 'Try fewer filters.', h('button', { class: 'primary', onclick: () => { back(); } }, 'Clear filters')) : empty('No books found', 'Try another title, author or topic.', elsewhere());
  const view = () => S.wrong ? empty('That search didn\u2019t work', S.wrong, h('button', { class: 'primary', onclick: () => search(S.text) }, 'Try again'), S.text && elsewhere())
    : S.mix ? S.mix.map(shuffled)
      : S.busy && !S.results?.length ? ghosts(across() * 3)
        : !S.results ? front() : !S.results.length ? none()
          : [grid(S.results), S.busy ? h('div', { class: 'elsewhere', role: 'status' }, h('span', { class: 'more-coming' }, 'Looking for more')) : S.text && h('div', { class: 'elsewhere' }, h('span', {}, 'Not here?'), elsewhere())].filter(Boolean);
  const fold = () => unfolded.clear();  // a description that was opened is short again the next time
  return { gather, S, fold, search, typing, sift, sifted, only, shuffle, back, view, draw, step, around, told, nothing, waiting, bookAt, goodreads, stars, cover: b => coverOf(b), want: async b => { await q.show(b); if (!b.owned) want(b); }, by: name => { q.close(); Object.assign(S, { by: name, text: name, results: null, busy: true, wrong: '', mix: null, one: false }); return q.visit().then(() => search(name)); } };
}
