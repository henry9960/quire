// The reader: a book's own pages in a frame, with Quire's bars, panel and tools around it.
// A place is the part of the book it is in and how many letters and digits of that part come before it, as sidecar.py counts them.
import { api, coverOf, fail, h, icon, mac, openOutside, prefs as kept, savePrefs, toast } from './ui.js';

const box = document.querySelector('#reader'), root = document.documentElement, prefs = kept.reader, still = matchMedia('(prefers-reduced-motion: reduce)');
const NS = 'http://www.w3.org/1999/xhtml';
// page, ink, link, and whether it is a dark page
const PAPERS = { black: ['Black', '#000', '#b9b6b1', '#79b0f5', true], dark: ['Dark', '#1f1f1f', '#d9d6d0', '#7ab8ff', true], sepia: ['Sepia', '#f1e8d6', '#3b3126', '#8a4b12', false], light: ['Light', '#fbfaf7', '#232323', '#0b5cc0', false] };
// The typefaces books are usually set in, each with what it is called on Windows and on a Mac. Only those this computer has are offered.
const has = (() => { const g = document.createElement('canvas').getContext('2d'), wide = f => { g.font = `72px ${f}`; return g.measureText('mmmwwwliag0OQ&').width; }; return name => ['monospace', 'serif'].some(f => wide(`"${name}", ${f}`) !== wide(f)); })();
const FACES = Object.fromEntries([['', 'Book\u2019s own', ['Sitka Text', 'Iowan Old Style', 'Georgia']], ['garamond', 'Garamond', ['EB Garamond', 'Garamond', 'Apple Garamond']], ['baskerville', 'Baskerville', ['Baskerville', 'Libre Baskerville', 'Baskerville Old Face']], ['caslon', 'Caslon', ['Adobe Caslon Pro', 'Libre Caslon Text', 'Big Caslon']],
  ['palatino', 'Palatino', ['Palatino Linotype', 'Palatino', 'Book Antiqua']], ['schoolbook', 'Schoolbook', ['Century Schoolbook', 'New Century Schoolbook']], ['bookman', 'Bookman', ['Bookman Old Style', 'Bookman']], ['bell', 'Bell', ['Bell MT']], ['centaur', 'Centaur', ['Centaur']], ['hoefler', 'Hoefler', ['Hoefler Text']], ['bookerly', 'Bookerly', ['Bookerly']], ['literata', 'Literata', ['Literata']],
  ['georgia', 'Georgia', ['Georgia']], ['charter', 'Charter', ['Charter', 'Bitstream Charter']], ['serif', 'Sitka', ['Sitka Text']], ['iowan', 'Iowan', ['Iowan Old Style']], ['times', 'Times', ['Times New Roman', 'Times']], ['sans', 'Sans', ['Inter', 'Segoe UI', 'Helvetica Neue']], ['wide', 'Verdana', ['Verdana']]]
  .filter(([k, , names]) => !k || names.some(has)).map(([k, name, names]) => [k, [name, `${names.map(n => `"${n}"`).join(', ')}, ${['sans', 'wide'].includes(k) ? 'sans-serif' : 'serif'}`]]));
const WIDTHS = { narrow: ['Narrow', 28], '': ['Medium', 34], wide: ['Wide', 44] }, SPACES = { tight: ['Tight', 1.35], '': ['Normal', 0], loose: ['Loose', 1.85] };
const MARKERS = { yellow: ['255, 207, 92', 'Yellow'], green: ['110, 205, 140', 'Green'], blue: ['110, 170, 255', 'Blue'], pink: ['255, 130, 175', 'Pink'] };
const TURNS = { '': 'Instant', slide: 'Slide', over: 'Over', fade: 'Fade', drift: 'Drift' };
// frame is the part of the book that is being read, and at is its number. Page by page there is only that one; when the book scrolls, view.parts are the ones that are laid out.
let book, id, at, frame, view, onclose, back, visiting, timer, loading = 0;

export const readerOpen = () => !box.hidden;
const seg = (label, all, now, pick) => h('div', { class: 'choice', role: 'group', 'aria-label': label }, h('span', {}, label), h('div', { class: 'opts' }, all.map(([k, text, more]) => h('button', { type: 'button', 'aria-pressed': String(k === now), onclick: () => pick(k), ...more }, text))));
const minutes = n => n < 1 ? 'less than a minute' : n < 60 ? `${Math.round(n)} min` : `${Math.floor(n / 60)} hr${Math.round(n % 60) ? ` ${Math.round(n % 60)} min` : ''}`;
const letterCount = text => (text.match(/[\p{L}\p{N}]/gu) || []).length;

// `to` opens it at a highlight: {spine, letters, length}, {percent} or {page}.
export async function openReader(bookId, closed, to) {
  prefs.size = Math.min(40, Math.max(12, +prefs.size || 19));
  for (const [k, all, usual] of [['theme', PAPERS, 'dark'], ['turn', TURNS, ''], ['width', WIDTHS, ''], ['space', SPACES, '']]) if (!Object.hasOwn(all, prefs[k] ?? '')) prefs[k] = usual;
  const info = await api(`/api/read/${bookId}`);
  book = info; id = bookId; onclose = closed; back = document.activeElement; visiting = !!to; at = 0;
  box.hidden = false; document.querySelector('#app').inert = true;
  if (info.kind === 'pdf') return drawPdf(to);
  let sum = 0;
  book.starts = book.sizes.map(s => (sum += s) - s); book.total = sum || 1; book.marks = []; book.words = null;
  draw(to);
  api(`/api/read/${id}/more`).then(more => { if (book !== info || !view) return; Object.assign(book, { words: more.words, speed: more.speed, marks: more.marks }); paint(); told(); if (!view.side.hidden) side(view.tab); }, () => {});
  const again = info.position?.percent >= 100, here = info.position, there = info.kindle;  // finished before, so this is another reading
  const newer = there && there.percent < 98 && !(here && !again && Math.abs(here.percent - there.percent) < .1);
  if (to) {
    // Looking something up doesn't move the reader's place, and Go back leads to it.
    if (newer && there.spine != null) view.trail.push({ spine: there.spine, letters: there.letters });
    else if (here && !again) view.trail.push({ spine: here.spine, fraction: here.fraction });
    if (to.spine != null) return show(to.spine, { letters: to.letters, length: to.length });
    toast(to.percent != null ? 'Opened near the highlight' : 'Quire couldn\u2019t find that highlight in the book');
    return goTo((to.percent || 0) / 100);
  }
  // Read on the Kindle since: carry on from there, with a way back to the place kept here.
  if (newer) {
    if (here && !again) view.trail.push({ spine: here.spine, fraction: here.fraction });
    toast(there.spine != null ? 'Opened at your place on the Kindle' : 'Opened near your place on the Kindle');
    return there.spine != null ? show(there.spine, { letters: there.letters }) : goTo(there.percent / 100);
  }
  await show(again ? 0 : here?.spine ?? 0, { fraction: again ? 0 : here?.fraction ?? 0 });
}

export function leave() {
  save(true); loading++; clearTimeout(view?.idle);
  box.hidden = true; box.replaceChildren(); view = null;
  document.querySelector('#app').inert = false;
  if (back?.isConnected) back.focus();
  onclose?.();
}

function dress() {
  const [, page, ink, link, dark] = PAPERS[prefs.theme];
  box.dataset.paper = dark ? 'dark' : 'light'; box.dataset.theme = prefs.theme;
  for (const [k, v] of Object.entries({ page, ink, link })) box.style.setProperty(`--${k}`, v);
}

function drawPdf(to) {
  book.pdf = true; dress();
  box.replaceChildren(h('header', { class: 'top' }, h('button', { onclick: leave }, icon('back'), to?.from || 'Library'), h('div', { class: 'names' }, h('b', {}, book.title))), h('iframe', { class: 'pdf', src: book.url + (to?.page ? `#page=${to.page}` : ''), title: book.title }));
  box.className = 'awake is-pdf';
}

function draw(to) {
  const tool = (pic, label, run, key) => h('button', { class: 'icon', title: key ? `${label} (${key})` : label, 'aria-label': label, onclick: run }, icon(pic));
  const slider = h('input', { type: 'range', min: 0, max: 1000, step: 1, 'aria-label': 'Position in the book', oninput: e => hint(e.target.value / 1000, true), onchange: e => { remember(); hint(null); goTo(e.target.value / 1000); } });
  const bar = h('div', { class: 'bar', onpointermove: e => { if (e.pointerType === 'mouse' && !e.buttons) { const r = slider.getBoundingClientRect(); hint(Math.max(0, Math.min(1, (e.clientX - r.left) / r.width))); } }, onpointerleave: () => hint(null) }, h('div', { class: 'ticks', 'aria-hidden': 'true' }), slider, h('output', { hidden: true }));
  view = { slider, bar, page: 0, pages: 1, trail: [], heads: [], mark: null, from: to?.from, nodes: [], tab: 'contents',
    top: h('header', { class: 'top' }, h('button', { onclick: leave }, icon('back'), to?.from || 'Library'), tool('contents', 'Contents, highlights and search', () => toggleSide(view.tab), 'T'),
      h('button', { class: 'return', hidden: true, onclick: goBack }, 'Go back'), h('div', { class: 'names' }, h('b', { title: book.title }, book.title), h('small', {})),
      tool('search', 'Search this book', () => toggleSide('search'), mac ? '\u2318F' : 'Ctrl F'), tool('ribbon', 'Bookmark this page', ribbon, 'B'), h('button', { class: 'icon leaves', onclick: () => tune('columns', view.two ? 'one' : 'two') }), h('button', { class: 'icon roller', onclick: () => tune('columns', view.scrolls ? prefs.paged || '' : 'scroll') }), h('button', { class: 'aa', title: 'Text and page', 'aria-label': 'Text and page', onclick: () => looks() }, 'Aa')),
    side: h('aside', { class: 'side', hidden: true, 'aria-label': 'Contents, highlights and search' }), paper: h('div', { class: 'paper' }), foot: h('footer', { class: 'foot' }, h('span', { class: 'where' }), bar, h('span', { class: 'far-in' })),
    says: h('div', { class: 'says', 'aria-hidden': 'true' }, h('span', {}), h('span', {})), aa: h('div', { class: 'looks', hidden: true, role: 'dialog', 'aria-label': 'Text and page' }), card: h('div', { class: 'pop', hidden: true }) };
  view.paper.append(h('i', { class: 'ribbon', hidden: true }), h('i', { class: 'fold', 'aria-hidden': 'true' }), view.says); set();
  const edge = (by, label, pic) => h('button', { class: `edge ${by < 0 ? 'left' : 'right'}`, 'aria-label': label, tabindex: -1, onclick: () => turn(book.rtl ? -by : by) }, icon(pic));
  box.replaceChildren(h('div', { class: 'desk' }, edge(-1, book.rtl ? 'Next page' : 'Previous page', 'back'), view.paper, edge(1, book.rtl ? 'Previous page' : 'Next page', 'next')), view.top, view.foot, view.side, view.aa, view.card);
  let last = -1;
  bar.querySelector('.ticks').append(...book.toc.filter(t => t.depth === 0).map(t => book.starts[t.spine] / book.total).filter(x => x > last + .004 && (last = x, x > .002)).slice(0, 120).map(x => h('i', { style: { left: `${100 * x}%` } })));
  dress(); wake(4000);
}

const newFrame = () => h('iframe', { title: book.title, sandbox: `allow-same-origin${mac ? ' allow-scripts' : ''}` });
// Lays the paper out for turning pages or for scrolling.
function set() {
  view.scrolls = prefs.columns === 'scroll'; view.roll?.remove(); view.parts = []; view.found = null; if (frame?.isConnected) frame.remove();
  box.classList.toggle('scrolls', view.scrolls);
  const b = view.top.querySelector('.roller'); b.replaceChildren(icon(view.scrolls ? 'one-page' : 'scroll'), view.scrolls ? 'Pages' : 'Scroll'); b.title = view.scrolls ? 'Turn pages (S)' : 'Scroll through the book (S)'; b.setAttribute('aria-label', b.title);
  if (!view.scrolls) { frame = newFrame(); view.parts = [{ spine: at, frame, nodes: [] }]; view.paper.querySelector('.fold').before(frame); return; }
  view.end = h('div', { class: 'the-end', hidden: true }, h('button', { type: 'button', onclick: ending }, 'You\u2019ve reached the end'));
  view.roll = h('div', { class: 'roll', tabindex: -1, onscroll: scrolled, onwheel: () => { visiting = false; }, onclick: e => { if (!e.target.closest('button')) bars(); } }, view.end);
  view.paper.querySelector('.fold').before(view.roll);
}
const focusPage = () => frame.focus({ preventScroll: true });
const bars = () => { if (box.classList.contains('awake')) box.classList.remove('awake'); else wake(5000); };

// -- the bars come when the mouse goes near them, and go while somebody reads ------------------------
function wake(rest = 2200) {
  if (!view) return;
  box.classList.add('awake'); clearTimeout(view.idle);
  view.idle = setTimeout(() => { if (view && view.side.hidden && view.aa.hidden && !box.querySelector('.top:hover, .foot:hover, .top :focus-visible')) box.classList.remove('awake'); }, rest);
}
box.addEventListener('pointermove', e => { if (view && (e.clientY < 80 || e.clientY > innerHeight - 90)) wake(); });
box.addEventListener('pointerdown', e => {
  if (!view) return;
  if (!e.target.closest('.looks, .aa')) view.aa.hidden = true;
  if (!e.target.closest('.pop')) shut();
  if (!e.target.closest('.side, .top') && innerWidth < 1100) view.side.hidden = true;
});

// Every book opens in its own typeface. Another one is kept for that book only.
const faceOf = () => { const k = prefs.faces?.[id]; return k && Object.hasOwn(FACES, k) ? k : ''; };
function setFace(k) { const others = Object.entries(prefs.faces || {}).filter(([b]) => b !== String(id)).slice(-60); prefs.faces = Object.fromEntries(k ? [...others, [id, k]] : others); tune(); }

// -- how the page looks -----------------------------------------------------------------------------
function styles() {
  const [, page, ink, link, dark] = PAPERS[prefs.theme], size = prefs.size, column = size * WIDTHS[prefs.width || ''][1], edge = 28;
  const scrolls = view.scrolls, desk = view.paper.parentElement, room = desk.clientWidth - parseFloat(getComputedStyle(desk).paddingLeft) - 2 * 44, least = size * 20 + edge;
  const two = scrolls || prefs.columns === 'one' ? false : prefs.columns === 'two' ? room > 2 * least : room > 2 * (size * 21 + edge) && room > size * 40 + 112;
  const wide = Math.min(room, two ? 2 * (column + 2 * edge) : column + 2 * edge);
  view.paper.style.width = scrolls ? '100%' : `${wide}px`; view.paper.style.setProperty('--column', `${wide}px`);
  view.paper.classList.toggle('two', two); view.two = two;
  const leaves = view.top.querySelector('.leaves'), says = two ? 'Show one page' : 'Show two pages';
  leaves.hidden = scrolls || !two && room <= 2 * least;  // there is only room for one
  leaves.replaceChildren(icon(two ? 'one-page' : 'two-pages'), two ? 'One page' : 'Two pages'); leaves.title = `${says} (P)`; leaves.setAttribute('aria-label', says);
  const w = scrolls ? wide : frame.clientWidth, gap = 2 * edge, col = two ? (w - gap * 2) / 2 : w - gap, top = 30, space = SPACES[prefs.space || ''][1], own = faceOf(), face = FACES[own][1];
  // A part that scrolls is as tall as what is in it, so nothing in it may go by the height of the window.
  const tall = scrolls ? 'auto' : '100%', runs = scrolls ? 'columns:auto!important;display:flow-root!important;position:static!important;' : `column-width:${col}px!important;column-gap:${gap}px!important;column-fill:auto!important;`;
  return `html{font-family:${face};height:${tall}!important;overflow:hidden!important;background:${page}!important;margin:0!important;padding:0!important}${scrolls ? 'html,body{writing-mode:horizontal-tb!important;min-height:0!important}' : ''}
    body{box-sizing:border-box!important;height:${tall}!important;width:auto!important;max-width:none!important;min-height:0!important;margin:0!important;padding:${top}px ${gap / 2}px ${scrolls ? 34 : 52}px!important;
      ${runs}background:${page}!important;color:${ink}!important;
      font-size:${size}px!important;line-height:${space || 1.55};overflow-wrap:break-word;font-kerning:normal;text-rendering:optimizeLegibility}
    ${own ? `body,body *:not(pre,code,kbd,samp,pre *,code *){font-family:${face}!important}` : ''}
    ${space ? `p,li,dd,blockquote,div{line-height:${space}!important}` : ''}
    ${prefs.align === 'left' ? 'p,li,dd,blockquote{text-align:left!important;hyphens:manual!important}' : prefs.align === 'both' ? 'p,li,dd{text-align:justify!important;hyphens:auto!important}' : ''}
    p{orphans:2;widows:2} h1,h2,h3,h4{break-after:avoid;break-inside:avoid;text-wrap:balance}
    #quire-room{position:absolute!important;top:0;width:1px;height:1px;visibility:hidden}
    img{height:auto!important} img:not(a img){cursor:zoom-in}
    img,svg,video{max-width:100%!important;max-height:${scrolls ? `${Math.max(200, desk.clientHeight - top - 60)}px` : `calc(100vh - ${top + 60}px)`}!important;object-fit:contain;break-inside:avoid}
    blockquote blockquote blockquote blockquote{margin-left:0!important;margin-right:0!important;padding-left:0!important;padding-right:0!important}
    img.quire-drawn{mix-blend-mode:${dark ? 'screen;filter:invert(1) brightness(.85)' : 'multiply'}}
    ::selection{background:rgba(70,140,255,${dark ? .42 : .3})}
    ${Object.entries(MARKERS).map(([k, [rgb]]) => `::highlight(${k}){background-color:rgba(${rgb},${dark ? .3 : .5})}`).join('')}
    ::highlight(noted){text-decoration:underline dotted 1.5px;text-underline-offset:4px} ::highlight(found){background-color:${dark ? 'rgba(255,170,60,.55)' : 'rgba(255,160,40,.65)'}}
    pre{white-space:pre-wrap!important} table{max-width:100%}
    ${dark ? `*{color:inherit!important;background-color:transparent!important;border-color:#555!important}` : ''} a,a *{color:${link}!important}`;
}

// Opens a part of the book in its frame. `wanted` says whether anybody is still waiting for it.
async function fill(p, wanted) {
  const loaded = new Promise(done => p.frame.addEventListener('load', done, { once: true }));
  p.frame.contentWindow.location.replace(book.spine[p.spine]);  // leaves nothing behind for the Back button
  await loaded;
  if (!wanted()) return false;
  const doc = p.frame.contentDocument;
  if (!doc?.body) return false;
  const style = doc.createElementNS(NS, 'style');
  style.id = 'quire-style'; style.textContent = styles();
  (doc.head || doc.documentElement).append(style);
  listen(doc, p);
  await doc.fonts?.ready;
  await Promise.all([...doc.images].filter(i => !i.complete).map(i => new Promise(r => { i.onload = i.onerror = r; setTimeout(r, 3000); })));
  if (!wanted()) return false;
  for (const pic of doc.images) if (drawn(pic)) pic.classList.add('quire-drawn');
  p.nodes = ruler(doc);
  return true;
}
async function show(spine, where = {}) {
  const mine = ++loading;
  at = Math.max(0, Math.min(book.spine.length - 1, spine)); shut(); view.found = null;
  if (view.scrolls) return roll(where, () => mine === loading && !!view);
  const p = view.parts[0]; p.spine = at;
  if (!where.kept) frame.style.visibility = 'hidden';
  if (!await fill(p, () => mine === loading && !!view)) { if (mine === loading && view) frame.style.visibility = ''; return; }
  const doc = frame.contentDocument;
  view.nodes = p.nodes; measure();
  const target = where.fragment && (doc.getElementById(where.fragment) || doc.getElementsByName(where.fragment)[0]);
  if (target) view.page = pageOf(target);
  else if (where.letters != null) {
    const spot = stretch(where.letters, 1);
    view.page = spot ? pageOf(spot) : 0;
    if (where.length) view.found = { spine: at, range: stretch(where.letters, where.length) };
  } else view.page = where.end ? view.pages - 1 : Math.floor((where.fraction || 0) * view.pages + 1e-6);
  paint(); settle();
  frame.style.visibility = '';
  if (at + 1 < book.spine.length) fetch(book.spine[at + 1]).then(r => r.blob()).catch(() => {});  // so that the next part is there at once
}

// -- scrolling ------------------------------------------------------------------------------------
// The parts of the book stand under each other, each in a frame as tall as its text. The ones before and after are fetched
// before they come into sight, and those far away are let go. view.page and view.pages count in heights of the window here, and needn't be whole.
const newPart = spine => { const p = { spine, frame: newFrame(), nodes: [], height: 0 }; p.box = h('div', { class: 'part waiting' }, p.frame); return p; };
const topOf = p => p.box.offsetTop;
function fit(p) {
  const doc = p.frame.contentDocument;
  p.frame.style.height = `${view.roll.clientHeight}px`;  // what goes by the height of the window gets the real one
  p.height = Math.max(1, Math.ceil(doc.body.getBoundingClientRect().height));
  p.frame.style.height = p.box.style.height = `${p.height}px`; p.box.classList.remove('waiting');
  p.heads = book.toc.map(t => { if (t.spine !== p.spine) return t.spine < p.spine ? -1 : Infinity; const el = t.fragment && doc.getElementById(t.fragment); return el ? el.getBoundingClientRect().top / step() : 0; });
}
// Does something to the parts while what is on the screen stays where it is.
function keeping(p, change) {
  const was = topOf(p) - view.roll.scrollTop; change();
  const by = topOf(p) - view.roll.scrollTop - was; if (by) view.roll.scrollTop += by;
}
function enter(p) { at = p.spine; frame = p.frame; view.nodes = p.nodes; view.heads = p.heads; view.rtl = false; }
// The next part, or the one before. One at a time, whoever asks.
function extend(parts, before) {
  return parts.busy = (parts.busy || Promise.resolve()).then(async () => {
    const side = parts.at(before ? 0 : -1), n = side && side.spine + (before ? -1 : 1), wanted = () => view?.parts === parts;
    if (!side || !wanted() || n < 0 || n >= book.spine.length) return;
    const p = newPart(n);
    if (before) side.box.before(p.box); else side.box.after(p.box);
    if (!await fill(p, wanted)) { if (!wanted()) return p.box.remove(); }
    if (before) { keeping(side, () => fit(p)); parts.unshift(p); } else { fit(p); parts.push(p); }
    watch(p); paint(p); view.end.hidden = parts.at(-1).spine < book.spine.length - 1;
  }).catch(() => {});
}
// Pictures and typefaces that come late make a part taller.
function watch(p) {
  p.watch = new ResizeObserver(() => { if (view?.parts.includes(p) && Math.abs(p.frame.contentDocument.body.getBoundingClientRect().height - p.height) > 1) { const here = view.parts.find(x => x.frame === frame) || p; keeping(topOf(p) < topOf(here) ? here : p, () => fit(p)); if (p === here) view.heads = p.heads; } });
  p.watch.observe(p.frame.contentDocument.body);
}
async function roll(where, wanted) {
  const r = view.roll, screen = r.clientHeight;
  let p = view.parts.find(x => x.spine === at), parts = view.parts;
  push = 0;
  if (!p) {
    view.parts = parts = []; r.replaceChildren(view.end); view.end.hidden = true; r.style.visibility = 'hidden';
    p = newPart(at); view.end.before(p.box);
    if (!await fill(p, wanted) && !wanted()) return;
    fit(p); parts.push(p); watch(p); view.end.hidden = at < book.spine.length - 1;
  }
  enter(p);
  const doc = frame.contentDocument, target = where.fragment && (doc.getElementById(where.fragment) || doc.getElementsByName(where.fragment)[0]), words = where.letters != null && stretch(where.letters, 1);
  const y = target ? target.getBoundingClientRect().top - 40 : words ? words.getBoundingClientRect().top - (where.length ? screen * .3 : 64) : where.end ? p.height - screen : (where.fraction || 0) * p.height;
  if (where.length && words) view.found = { spine: at, range: stretch(where.letters, where.length) };
  // Near the end of a part, there has to be something under it.
  while (parts.at(-1).spine < book.spine.length - 1 && r.scrollHeight - topOf(p) - y < screen) { const n = parts.length; await extend(parts); if (!wanted()) return; if (parts.length === n) break; }
  while (topOf(p) + y < 0 && parts[0].spine > 0) { const n = parts.length; await extend(parts, true); if (!wanted()) return; if (parts.length === n) break; }
  r.scrollTop = topOf(p) + y; r.style.visibility = '';
  paint(); placeNow(p); rested();
}
// Where in the book the window is: at what stands a little below its top.
function placeNow(sure) {
  const r = view.roll, line = r.scrollTop + r.clientHeight * .2, p = sure || view.parts.findLast(x => topOf(x) <= line) || view.parts[0];
  if (!p) return;
  if (p.frame !== frame) enter(p);
  view.pages = p.height / step(); view.page = Math.max(0, Math.min(view.pages, (r.scrollTop - topOf(p)) / step()));
}
const atEnd = () => { const r = view.roll; return view.parts.at(-1)?.spine === book.spine.length - 1 && r.scrollHeight - r.scrollTop - r.clientHeight < 3; };
let toldAt = 0, resting, lastTop = 0;
function scrolled() {
  if (!view?.scrolls || view.roll.style.visibility === 'hidden' || !view.parts.length) return;
  const top = view.roll.scrollTop, moved = Math.abs(top - lastTop); lastTop = top;
  placeNow();
  if (moved > 2 && moved < 400) { if (!view.card.classList.contains('writing')) shut(); if (view.side.hidden && view.aa.hidden && !box.querySelector('.top:hover, .foot:hover')) box.classList.remove('awake'); }
  if (performance.now() - toldAt > 120) { toldAt = performance.now(); told(); }
  grow(); clearTimeout(resting); resting = setTimeout(rested, 140);
}
function rested() {
  if (!view?.scrolls || !view.parts.length) return;
  view.mark = firstLetter(); told(); prune(); grow(true);
  clearTimeout(timer); timer = setTimeout(save, 700);
}
// What comes above moves everything, so that is left until the hand rests, unless there is no time.
async function grow(calm) {
  const parts = view.parts, r = view.roll;
  if (parts.growing) { parts.again ||= calm; return; }
  parts.growing = true;
  for (let n = 0; n < 40 && view?.parts === parts; n++) {
    const s = r.clientHeight, more = parts.length;
    if (parts.at(-1).spine < book.spine.length - 1 && r.scrollHeight - r.scrollTop - s < 3 * s) await extend(parts);
    else if (parts[0].spine > 0 && r.scrollTop < (calm || parts.again ? 2.5 : .6) * s) await extend(parts, true);
    else break;
    if (parts.length === more) break;
  }
  parts.growing = parts.again = false;
}
function prune() {
  const r = view.roll, parts = view.parts, far = 8 * r.clientHeight, here = parts.find(p => p.frame === frame);
  if (parts.growing || !here) return;
  const gone = parts.filter(p => p !== here && (topOf(p) + p.height < r.scrollTop - far || topOf(p) > r.scrollTop + r.clientHeight + far));
  if (!gone.length) return;
  keeping(here, () => { for (const p of gone) { p.watch?.disconnect(); p.box.remove(); parts.splice(parts.indexOf(p), 1); } view.end.hidden = parts.at(-1).spine < book.spine.length - 1; });
}
// The keyboard moves the text along, and more so when a key is held.
let push = 0, pushing = false;
function glide(by) {
  const r = view.roll; visiting = false;
  if (still.matches) { r.scrollTop += by; return; }
  push = Math.max(-3 * r.clientHeight, Math.min(3 * r.clientHeight, push * by < 0 ? by : push + by));
  if (pushing) return;
  pushing = true; let before = performance.now();
  const go = now => {
    if (!view?.scrolls || view.roll !== r) { pushing = false; push = 0; return; }
    const d = Math.sign(push) * Math.min(Math.abs(push), Math.max(1, Math.round(Math.abs(push) * (1 - Math.exp(-Math.min(50, now - before) / 80))))), was = r.scrollTop; before = now;
    r.scrollTop += d; push -= d;
    if (Math.abs(push) < 1 || r.scrollTop === was) { pushing = false; push = 0; } else requestAnimationFrame(go);
  };
  requestAnimationFrame(go);
}

// Whether a picture is ink on white paper, such as an ornament or a drawing. The page's own colours show through those.
function drawn(pic) {
  if (!pic.naturalWidth || pic.naturalWidth > 2400) return false;
  const c = document.createElement('canvas'), n = c.width = c.height = 24, g = c.getContext('2d', { willReadFrequently: true });
  try { g.drawImage(pic, 0, 0, n, n); } catch { return false; }
  const d = g.getImageData(0, 0, n, n).data;
  let white = 0;
  for (let i = 0; i < d.length; i += 4) {
    if (d[i + 3] < 250 || Math.max(d[i], d[i + 1], d[i + 2]) - Math.min(d[i], d[i + 1], d[i + 2]) > 26) return false;
    if (d[i] > 235) white++;
  }
  return white > n * n * .55 && [0, n - 1, n * (n - 1), n * n - 1].every(i => d[4 * i] > 235);
}

function listen(doc, p) {
  doc.addEventListener('keydown', keys);
  doc.addEventListener('click', e => click(e, doc, p));
  doc.addEventListener('auxclick', e => { if (e.target.closest?.('a')) e.preventDefault(); });  // would open the link outside Quire without asking
  doc.addEventListener('wheel', wheel, { passive: true });
  for (const kind of ['dragover', 'drop', 'dragstart']) doc.addEventListener(kind, e => e.preventDefault());
  doc.addEventListener('pointerdown', () => { view.aa.hidden = true; view.wasOpen = !view.card.hidden; shut(); });
  doc.addEventListener('pointerup', () => setTimeout(() => { if (view && doc === p.frame.contentDocument) { hold(); picked(doc, p); } }));
  doc.defaultView.addEventListener('scroll', () => { if (view?.scrolls) doc.defaultView.scrollTo(0, 0); else if (view && !view.sliding) hold(); }, { passive: true });  // selecting words pulls the page along
  doc.addEventListener('mousemove', e => { const y = e.clientY + p.frame.getBoundingClientRect().top; if (y < 80 || y > innerHeight - 90) wake(); });
}

// -- letters and places --------------------------------------------------------------------------
// Every stretch of text on the page, with how many letters come before it.
function ruler(doc) {
  const walk = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT, t => t.parentElement.closest('rt, rp') ? NodeFilter.FILTER_SKIP : NodeFilter.FILTER_ACCEPT), out = [];
  let n = 0;
  while (walk.nextNode()) { const count = letterCount(walk.currentNode.data); if (count) out.push({ node: walk.currentNode, from: n, count }); n += count; }
  return out;
}
function spot(n, all = view.nodes) {  // the letter that has n before it: [node, where it starts, where it ends]
  let low = 0, high = all.length - 1;
  while (low < high) { const mid = (low + high + 1) >> 1; if (all[mid].from <= n) low = mid; else high = mid - 1; }
  const one = all[low];
  if (!one || n < 0 || n >= one.from + one.count) return null;
  let left = n - one.from;
  for (const m of one.node.data.matchAll(/[\p{L}\p{N}]/gu)) if (left-- === 0) return [one.node, m.index, m.index + m[0].length];
  return null;
}
function stretch(from, length, nodes = view.nodes) {
  const a = spot(from, nodes), z = spot(from + length - 1, nodes);
  if (!a || !z) return null;
  const r = a[0].ownerDocument.createRange(); r.setStart(a[0], a[1]); r.setEnd(z[0], z[2]);
  return r;
}
// How many letters come before a point in the text.
function lettersTo(node, offset, nodes = view.nodes) {
  const r = node.ownerDocument.createRange(); r.setStart(node, offset);
  let n = 0;
  for (const x of nodes) {
    if (x.node === node) return x.from + letterCount(node.data.slice(0, offset));
    if (r.comparePoint(x.node, 0) >= 0) return x.from;
    n = x.from + x.count;
  }
  return n;
}
const bodyStyle = () => frame.contentWindow.getComputedStyle(frame.contentDocument.body), step = () => view.scrolls ? view.roll.clientHeight : frame.clientWidth, isRtl = () => view.rtl;
const pageOf = what => { const r = what.getClientRects?.()[0] || what.getBoundingClientRect(); return view.scrolls ? r.top / step() : Math.floor((Math.abs(r.left + frame.contentWindow.scrollX) + 2) / step()); };
const remember = () => { visiting = false; view.trail.push({ spine: at, fraction: view.page / view.pages }); if (view.trail.length > 30) view.trail.shift(); };
function goBack() { const to = view.trail.pop(); visiting = false; if (to) turnTo(() => show(to.spine, { ...to, kept: true }), -1); }

function measure() {
  // A cover, or a picture without words, goes in the middle when two pages are open.
  const lone = view.two && !view.nodes.length && frame.contentDocument.querySelectorAll('img, svg').length === 1;
  frame.style.translate = lone ? `${isRtl() ? -25 : 25}%` : '';
  const doc = frame.contentDocument;
  view.rtl = bodyStyle().direction === 'rtl';
  view.pages = Math.max(1, Math.ceil((doc.body.scrollWidth - 30) / step()));
  // Reserve room so the final page can scroll all the way into place.
  let room = doc.getElementById('quire-room');
  if (!room) { room = doc.createElementNS(NS, 'div'); room.id = 'quire-room'; doc.documentElement.append(room); }
  room.style.left = room.style.right = '';
  room.style[view.rtl ? 'right' : 'left'] = `${view.pages * step() - 1}px`;
  // The page each entry of the contents starts on. Those of other parts are before or after all of these.
  view.heads = book.toc.map(t => { if (t.spine !== at) return t.spine < at ? -1 : Infinity; const el = t.fragment && doc.getElementById(t.fragment); return el ? pageOf(el) : 0; });
}
const placed = () => (isRtl() ? -1 : 1) * view.page * step();
function hold() { if (view.scrolls) return; const w = frame?.contentWindow; if (w && !view.sliding && Math.abs(w.scrollX - placed()) > 1) w.scrollTo(placed(), 0); }
function settle() {
  view.page = Math.max(0, Math.min(view.pages - 1, view.page));
  if (!view.sliding) frame.contentWindow.scrollTo(placed(), 0);
  view.mark = firstLetter(); told();
  clearTimeout(timer); timer = setTimeout(save, 700);
}
// The first letter on the page. After the text is laid out again, the page that holds it is shown.
function firstLetter() {
  const from = view.page * step();
  let low = 0, high = view.nodes.length - 1;
  const along = r => view.scrolls ? r.getBoundingClientRect().top + 4 : Math.abs(r.getBoundingClientRect().left + frame.contentWindow.scrollX), starts = n => { const r = stretch(n.from + n.count - 1, 1); return r ? along(r) : 0; };
  while (low < high) { const mid = (low + high) >> 1; if (starts(view.nodes[mid]) < from) low = mid + 1; else high = mid; }
  const n = view.nodes[low];
  if (!n) return null;
  let a = n.from, z = n.from + n.count - 1;
  while (a < z) { const mid = (a + z) >> 1, r = stretch(mid, 1); if (along(r) < from) a = mid + 1; else z = mid; }
  return a;
}
const percent = () => (view.scrolls ? atEnd() : at === book.spine.length - 1 && view.page === view.pages - 1) ? 100 : 100 * (book.starts[at] + book.sizes[at] * view.page / view.pages) / book.total;
const current = () => view.heads.findLastIndex(p => p <= view.page + (view.scrolls ? .2 : 0));
// Minutes from here to a place: an entry of the contents, or the end of the book.
function until(next) {
  if (!book.words) return null;
  const end = next == null ? null : book.toc[next], same = end?.spine === at, upto = same ? view.heads[next] : view.pages;
  let words = book.words[at] * Math.max(0, upto - view.page) / view.pages;
  if (!same) for (let i = at + 1; i < (end ? end.spine : book.words.length); i++) words += book.words[i] || 0;
  return words / book.speed;
}
function told() {
  if (!view) return;
  const done = percent(), now = current(), chapter = book.toc[now]?.title || '', next = book.toc.findIndex((t, i) => i > now && t.depth <= (book.toc[now]?.depth ?? 0) && view.heads[i] > view.page), left = until(next < 0 ? null : next), whole = until(null);
  view.slider.value = done * 10; view.bar.style.setProperty('--done', `${done}%`);
  const time = left == null ? '' : `${minutes(left)} left in ${next < 0 ? 'the book' : 'this chapter'}`;
  view.says.replaceChildren(h('span', {}, chapter), h('span', {}, [time, `${Math.round(done)}%`].filter(Boolean).join(', ')));
  view.top.querySelector('.names small').textContent = chapter;
  view.foot.querySelector('.where').textContent = time; view.foot.querySelector('.far-in').textContent = `${Math.round(done)}%`;
  view.foot.querySelector('.far-in').title = whole == null ? '' : `${minutes(whole)} left in the book`;
  view.top.querySelector('.return').hidden = !view.trail.length;
  const here = bookmarkHere(); view.paper.querySelector('.ribbon').hidden = !here; view.top.querySelector('[aria-label="Bookmark this page"]').setAttribute('aria-pressed', String(!!here));
  for (const b of view.side.querySelectorAll('.chapters button')) { if (+b.dataset.i === now) b.setAttribute('aria-current', 'true'); else b.removeAttribute('aria-current'); }
}
function hint(share, live) {
  const out = view.bar.querySelector('output');
  if (share == null) { out.hidden = true; return; }
  let i = book.starts.length - 1; while (i > 0 && book.starts[i] > share * book.total) i--;
  const chapter = book.toc.findLast(t => t.spine <= i);
  out.hidden = false; out.style.left = `${100 * share}%`; out.textContent = [chapter?.title, `${Math.round(100 * share)}%`].filter(Boolean).join(', ');
  if (live) wake();
}
function save(now) {
  clearTimeout(timer);
  if (!view || book.pdf || visiting) return;
  api(`/api/read/${id}/position`, { method: 'PUT', json: { spine: at, fraction: view.page / view.pages, percent: percent() } }).catch(now === true ? () => {} : fail);
}

// -- turning ------------------------------------------------------------------------------------
// At once, or in one of the ways there are to choose from. `change` puts the other page there, and by is the way it goes.
let moving;
async function turnTo(change, by) {
  const how = still.matches ? '' : prefs.turn, way = isRtl() ? -by : by;
  if (!how || !by || view.scrolls) return change();
  moving?.skipTransition?.(); moving?.finish?.(); moving = null;
  if (how === 'over' && document.startViewTransition) {
    root.dataset.turning = way > 0 ? 'on' : 'back';
    const t = moving = document.startViewTransition(change);
    t.finished.catch(() => {}).then(() => { if (moving === t) { delete root.dataset.turning; moving = null; } });
    return t.updateCallbackDone.catch(() => {});
  }
  const far = { slide: view.paper.clientWidth * .5, drift: 22 }[how] || 0, frames = (a, b) => [a, b].map(([x, o]) => ({ transform: `translateX(${x}px)`, opacity: o }));
  await (moving = frame.animate(frames([0, 1], [-way * far, 0]), { duration: how === 'slide' ? 130 : 85, easing: 'ease-in', fill: 'forwards' })).finished.catch(() => {});
  const out = moving; await change(); out?.cancel();
  moving = frame.animate(frames([way * far, 0], [0, 1]), { duration: how === 'slide' ? 240 : 230, easing: 'cubic-bezier(.22, 1, .36, 1)' });
}
// Within a chapter the pages lie side by side, so sliding moves along them.
let sliding = 0;
function slide() {
  const w = frame.contentWindow, from = w.scrollX, to = placed(), began = performance.now(), mine = ++sliding; view.sliding = true;
  const move = now => {
    if (mine !== sliding || !view) return;
    const t = Math.min(1, (now - began) / 340), eased = 1 - (1 - t) ** 3;
    w.scrollTo(from + (to - from) * eased, 0);
    if (t < 1) requestAnimationFrame(move); else { view.sliding = false; hold(); view.mark = firstLetter(); }
  };
  requestAnimationFrame(move);
}
export function turn(by) {
  if (view?.scrolls) { if (view.roll.style.visibility === 'hidden') return; if (by > 0 && atEnd()) return ending(); return glide(by * (view.roll.clientHeight - 80)); }
  if (!view || frame.style.visibility === 'hidden') return;
  visiting = false; shut(); view.found = null; if (view.side.hidden && view.aa.hidden) box.classList.remove('awake');
  const next = view.page + by;
  if (next < 0) { if (at > 0) turnTo(() => show(at - 1, { end: true, kept: true }), by).catch(fail); }
  else if (next >= view.pages) { if (at < book.spine.length - 1) turnTo(() => show(at + 1, { kept: true }), by).catch(fail); else ending(); }
  else if (prefs.turn === 'slide' && !still.matches) { view.page = next; slide(); settle(); }
  else turnTo(() => { view.page = next; settle(); }, by).catch(fail);
}
function goTo(fraction) {
  const want = fraction * book.total;
  let i = book.starts.length - 1;
  while (i > 0 && book.starts[i] > want) i--;
  return show(i, { fraction: Math.min(.999, (want - book.starts[i]) / Math.max(1, book.sizes[i])) }).catch(fail);
}
function chapterStep(by) {
  const now = current(), n = by > 0 ? book.toc.findIndex((t, i) => i > now && view.heads[i] > view.page) : view.heads[now] >= 0 && view.heads[now] < view.page ? now : now - 1, to = book.toc[n];
  if (to) { remember(); turnTo(() => show(to.spine, { fragment: to.fragment, kept: true }), by).catch(fail); }
}

// -- after something changed how the text runs ----------------------------------------------------
function tune(key, value) {
  if (key === 'columns' && value !== 'scroll') prefs.paged = value;
  if (key) prefs[key] = value; savePrefs(); dress();
  if (view.scrolls === (prefs.columns === 'scroll')) restyle();
  else { const where = view.mark != null ? { letters: view.mark } : { fraction: view.page / view.pages }; set(); show(at, where).then(() => focusPage()).catch(fail); }
  if (!view.aa.hidden) looks(true);
}
function restyle() {
  if (view?.scrolls) {
    const here = view.parts.find(p => p.frame === frame); if (!here) return;
    const mark = view.mark, was = mark != null && stretch(mark, 1), above = was ? was.getBoundingClientRect().top + topOf(here) - view.roll.scrollTop : 0, part = view.page / view.pages, css = styles();
    for (const p of view.parts) { const s = p.frame.contentDocument.getElementById('quire-style'); if (s) s.textContent = css; }
    for (const p of view.parts) fit(p);
    const now = mark != null && stretch(mark, 1);
    enter(here); view.roll.scrollTop = topOf(here) + (now ? now.getBoundingClientRect().top - above : part * here.height);
    placeNow(); view.mark = mark; told(); grow(true); return;
  }
  const style = view && frame.contentDocument?.getElementById('quire-style');
  if (!style) return;
  const mark = view.mark, fraction = view.page / view.pages;
  style.textContent = styles(); measure();
  const spot = mark != null && stretch(mark, 1);
  view.page = spot ? pageOf(spot) : Math.floor(fraction * view.pages + 1e-6);
  settle(); view.mark = mark;
}
function looks(stay) {
  const a = view.aa; shut(); if (!stay && !a.hidden) { a.hidden = true; return; }
  a.hidden = false; wake(); view.side.hidden = innerWidth < 1100 ? true : view.side.hidden;
  const focus = [...a.querySelectorAll('button')].indexOf(document.activeElement);
  a.replaceChildren(...[h('div', { class: 'papers', role: 'group', 'aria-label': 'Page colour' }, Object.entries(PAPERS).map(([k, [name, page, ink]]) => h('button', { type: 'button', style: { background: page, color: ink }, 'aria-pressed': String(prefs.theme === k), title: name, onclick: () => tune('theme', k) }, h('b', {}, 'Aa'), name))),
    h('div', { class: 'sizes', role: 'group', 'aria-label': 'Text size' }, h('button', { type: 'button', 'aria-label': 'Smaller text', disabled: prefs.size <= 12, onclick: () => tune('size', prefs.size - 1) }, 'A'), h('span', {}, prefs.size), h('button', { type: 'button', 'aria-label': 'Larger text', disabled: prefs.size >= 40, onclick: () => tune('size', prefs.size + 1) }, 'A')),
    h('div', { class: 'faces', role: 'group', 'aria-label': 'Typeface' }, Object.entries(FACES).map(([k, [name, face]]) => h('button', { type: 'button', style: { fontFamily: face }, 'aria-pressed': String(faceOf() === k), onclick: () => setFace(k) }, name))),
    seg('Lines', Object.entries(SPACES).map(([k, [t]]) => [k, t]), prefs.space || '', k => tune('space', k)), seg('Width', Object.entries(WIDTHS).map(([k, [t]]) => [k, t]), prefs.width || '', k => tune('width', k)),
    seg('Edges', [['', 'Book\u2019s'], ['left', 'Left'], ['both', 'Even']], prefs.align || '', k => tune('align', k)), seg('Pages', [['', 'Auto'], ['one', 'One'], ['two', 'Two'], ['scroll', 'Scroll']], prefs.columns || '', k => tune('columns', k)),
    !view.scrolls && h('div', { class: 'turning' }, seg('Turning a page', Object.entries(TURNS), prefs.turn || '', k => tune('turn', k)))].filter(Boolean));
  if (stay && focus >= 0) a.querySelectorAll('button')[focus]?.focus();
}

// -- highlights -----------------------------------------------------------------------------------
function paint(only) {
  for (const p of only ? [only] : view?.parts || []) {
    const w = p.frame.contentWindow, doc = p.frame.contentDocument;
    if (!p.nodes.length || !doc?.body) continue;
    p.shown = book.marks.filter(m => m.spine === p.spine && m.kind === 'highlight' && m.length).map(m => ({ m, range: stretch(m.letters, m.length, p.nodes) })).filter(x => x.range);
    if (!w.CSS?.highlights || !w.Highlight) continue;  // an older browser still has them in the panel
    const put = (name, ranges) => ranges.length ? w.CSS.highlights.set(name, new w.Highlight(...ranges)) : w.CSS.highlights.delete(name);
    for (const k of Object.keys(MARKERS)) put(k, p.shown.filter(x => x.m.colour === k).map(x => x.range));
    put('noted', p.shown.filter(x => x.m.note).map(x => x.range)); put('found', view.found?.range && view.found.spine === p.spine ? [view.found.range] : []);
  }
}
const shut = () => { if (view) { view.card.hidden = true; view.card.className = 'pop'; } };
// Something small beside some words on the page.
function beside(range, kind, ...kids) {
  const c = view.card, f = range.startContainer.ownerDocument.defaultView.frameElement.getBoundingClientRect(), all = [...range.getClientRects()].filter(r => r.width && r.right > 0 && r.left < f.width), first = all[0] || range.getBoundingClientRect(), last = all.at(-1) || first;
  c.className = `pop ${kind}`; c.replaceChildren(...kids.flat(2).filter(Boolean)); c.hidden = false;
  const w = c.offsetWidth, tall = c.offsetHeight, mid = f.left + (first.left + first.right) / 2, above = f.top + first.top - tall - 10, below = f.top + last.bottom + 10;
  c.style.left = `${Math.max(12, Math.min(innerWidth - w - 12, mid - w / 2))}px`;
  c.style.top = `${above > 12 ? above : Math.min(innerHeight - tall - 12, below)}px`;
}
const pens = (now, pick) => h('div', { class: 'pens', role: 'group', 'aria-label': 'Highlight' }, Object.entries(MARKERS).map(([k, [rgb, name]]) => h('button', { type: 'button', style: { '--pen': `rgb(${rgb})` }, title: name, 'aria-label': `Highlight ${name.toLowerCase()}`, 'aria-pressed': String(k === now), onclick: () => pick(k) })));
const small = (pic, label, run) => h('button', { type: 'button', class: 'icon', title: label, 'aria-label': label, onclick: run }, icon(pic));
function picked(doc, p) {
  const s = doc.getSelection(), text = s?.toString().trim();
  if (!text || !s.rangeCount || s.isCollapsed) return;
  const range = s.getRangeAt(0).cloneRange(), from = lettersTo(range.startContainer, range.startOffset, p.nodes), length = lettersTo(range.endContainer, range.endOffset, p.nodes) - from;
  if (length < 1) return;
  const what = { text, from, length, spine: p.spine }, done = () => { s.removeAllRanges(); shut(); };
  view.picked = what;
  beside(range, 'tools', pens(null, k => mark(what, k).then(done).catch(fail)), small('note', 'Write a note', () => mark(what, prefs.pen || 'yellow').then(m => { done(); noteOn(m); }).catch(fail)), small('copy', 'Copy', () => copy(text).then(done)),
    text.length < 60 && small('book', 'Look it up', () => meaning(range, text)), text.length < 80 && small('search', 'Search the book for it', () => { done(); find(text); }));
}
async function copy(text) { try { await navigator.clipboard.writeText(text); toast('Copied'); } catch { fail(new Error('Copying didn\u2019t work.')); } }
async function mark({ text, from, length, spine }, colour) {
  prefs.pen = colour; savePrefs();
  const { mark: m } = await api(`/api/read/${id}/marks`, { method: 'POST', json: { kind: 'highlight', spine, letters: from, length, percent: percent(), text, colour } });
  book.marks.push(m); book.marks.sort((a, b) => a.spine - b.spine || a.letters - b.letters); changed();
  return m;
}
const changed = () => { paint(); told(); if (!view.side.hidden && view.tab === 'marks') side('marks'); };
const rangeFor = m => { const p = view.parts.find(x => x.spine === m.spine); return p?.shown?.find(x => x.m === m)?.range || p && stretch(m.letters, 1, p.nodes); };
async function change(m, what) { await api(`/api/marks/${m.id}`, { method: 'PUT', json: what }); Object.assign(m, what); changed(); }
async function drop(m) { shut(); try { await api(`/api/marks/${m.id}`, { method: 'DELETE' }); book.marks = book.marks.filter(x => x !== m); changed(); } catch (e) { fail(e); } }
function openMark(m) {
  const range = rangeFor(m); if (!range) return;
  beside(range, m.note ? 'tools noted' : 'tools', m.note && h('p', {}, m.note), h('div', { class: 'line' }, m.own ? pens(m.colour, k => change(m, { colour: k }).then(() => openMark(m)).catch(fail)) : h('span', { class: 'from' }, 'From your e-reader'),
    m.own && small('note', m.note ? 'Edit the note' : 'Write a note', () => noteOn(m)), small('copy', 'Copy', () => copy(m.text).then(shut)), m.own && small('bin', 'Remove', () => drop(m))));
}
function noteOn(m) {
  const range = rangeFor(m); if (!range) return;
  const text = h('textarea', { rows: 3, maxlength: 20000, placeholder: 'What do you think?', 'aria-label': 'Note', value: m.note, onkeydown: e => { e.stopPropagation(); if (e.key === 'Escape') shut(); if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) keep(); } });
  const keep = () => change(m, { note: text.value.trim() }).then(shut).catch(fail);
  beside(range, 'writing', text, h('div', { class: 'line' }, h('button', { type: 'button', class: 'plain', onclick: shut }, 'Cancel'), h('button', { type: 'button', class: 'primary', onclick: keep }, 'Save')));
  text.focus({ preventScroll: true });
}
async function meaning(range, text) {
  const wait = [h('b', {}, text), h('p', { class: 'dim' }, 'Looking it up')];
  beside(range, 'means', wait); const mine = view.card.firstChild;
  let got; try { got = await api(`/api/meaning?${new URLSearchParams({ of: text })}`); } catch (e) { got = { word: text, meanings: [], wrong: e.message }; }
  if (!view || view.card.firstChild !== mine || view.card.hidden) return;
  beside(range, 'means', h('b', {}, got.title || got.word), got.meanings.map(m => h('p', {}, h('i', {}, m.kind), ` ${m.text}`)), got.about && h('p', {}, got.about), got.wrong ? h('p', { class: 'dim' }, got.wrong) : !got.meanings.length && !got.about && h('p', { class: 'dim' }, 'Nothing found for this.'),
    got.link && h('button', { type: 'button', class: 'link', onclick: () => openOutside(got.link) }, got.about ? 'Read more on Wikipedia' : 'Read more on Wiktionary'));
}

// -- bookmarks ------------------------------------------------------------------------------------
function bookmarkHere() {
  const from = view.mark ?? 0, next = view.page + 1 < view.pages;
  return book.marks.find(m => m.kind === 'bookmark' && m.spine === at && m.own && (() => { const r = stretch(m.letters, 1); return r ? view.scrolls ? pageOf(r) > view.page - .02 && pageOf(r) < view.page + .95 : pageOf(r) === view.page : m.letters === from && !next; })());
}
async function ribbon() {
  const now = bookmarkHere();
  if (now) return drop(now);
  const from = view.mark ?? 0, some = stretch(from, Math.min(90, Math.max(1, (view.nodes.at(-1)?.from ?? 0) + (view.nodes.at(-1)?.count ?? 0) - from)));
  try { const { mark: m } = await api(`/api/read/${id}/marks`, { method: 'POST', json: { kind: 'bookmark', spine: at, letters: from, percent: percent(), words: some?.toString() || '' } }); book.marks.push(m); book.marks.sort((a, b) => a.spine - b.spine || a.letters - b.letters); changed(); } catch (e) { fail(e); }
}

// -- the panel: contents, highlights, search -------------------------------------------------------
function toggleSide(tab) {
  if (!view.side.hidden && view.tab === tab) { view.side.hidden = true; box.classList.remove('sided'); wake(); focusPage(); return restyle(); }
  const was = view.side.hidden; view.side.hidden = false; box.classList.add('sided'); side(tab); wake(); if (was) restyle();
}
function side(tab) {
  view.tab = tab;
  const go = (m, extra) => { remember(); if (innerWidth < 1100) toggleSide(view.tab); show(m.spine, { letters: m.letters, ...extra }).then(() => { visiting = false; }).catch(fail); }, chapterAt = m => book.toc.findLast(t => t.spine < m.spine || t.spine === m.spine && !t.fragment || t.spine === m.spine)?.title || '';
  const tabs = h('div', { class: 'opts', role: 'tablist' }, [['contents', 'Contents'], ['marks', 'Highlights'], ['search', 'Search']].map(([k, t]) => h('button', { type: 'button', role: 'tab', 'aria-selected': String(k === tab), 'aria-pressed': String(k === tab), onclick: () => side(k) }, t)));
  let body;
  if (tab === 'contents') {
    const now = current(), spans = book.words && book.toc.map((t, i) => { const next = book.toc.find((x, j) => j > i && x.spine > t.spine); let n = 0; for (let k = t.spine; k < (next ? next.spine : book.words.length); k++) n += book.words[k] || 0; return n / book.speed; });
    body = book.toc.length ? h('nav', { class: 'chapters' }, book.toc.map((t, i) => h('button', { type: 'button', 'data-i': i, style: { paddingLeft: `${12 + t.depth * 16}px` }, 'aria-current': i === now && 'true', class: view.heads[i] < view.page && i < now && 'past', onclick: () => { remember(); if (innerWidth < 1100) toggleSide('contents'); show(t.spine, { fragment: t.fragment }).catch(fail); } }, h('span', {}, t.title), spans && spans[i] >= 1 && (i === 0 || book.toc[i - 1].spine !== t.spine) && h('small', {}, minutes(spans[i]))))) : h('p', { class: 'dim' }, 'This book has no contents.');
  } else if (tab === 'marks') {
    body = book.marks.length ? h('div', { class: 'marks' }, book.marks.map(m => h('article', { class: m.kind, style: { '--pen': `rgb(${MARKERS[m.colour]?.[0] || MARKERS.yellow[0]})` } }, h('button', { type: 'button', onclick: () => go(m, m.length ? { length: m.length } : {}) }, m.kind === 'bookmark' ? [h('b', {}, icon('ribbon'), 'Bookmark'), h('span', { class: 'cut' }, m.words)] : h('span', {}, m.text), m.note && h('em', {}, m.note), h('small', {}, chapterAt(m))), m.own && small('bin', 'Remove', () => drop(m))))) : h('p', { class: 'dim' }, 'Select some words to highlight them, or press B to bookmark a page.');
  } else {
    const found = h('div', { class: 'hits' }), input = h('input', { type: 'search', placeholder: 'Search this book', 'aria-label': 'Search this book', value: view.sought || '', oninput: () => { clearTimeout(view.asking); view.asking = setTimeout(() => look(input.value), 220); }, onkeydown: e => { e.stopPropagation(); if (e.key === 'Escape') toggleSide('search'); if (e.key === 'Enter') look(input.value); } });
    let n = 0;
    const look = async text => {
      const mine = ++n; view.sought = text; clearTimeout(view.asking);
      if (text.trim().length < 2) return found.replaceChildren();
      let got; try { got = await api(`/api/read/${id}/search?${new URLSearchParams({ q: text })}`); } catch (e) { if (mine === n) found.replaceChildren(h('p', { class: 'dim' }, e.message)); return; }
      if (mine !== n) return;
      let last = null;
      found.replaceChildren(h('p', { class: 'dim' }, got.total ? `${got.total.toLocaleString()} ${got.total === 1 ? 'place' : 'places'}${got.total > got.found.length ? `, the first ${got.found.length} are here` : ''}` : 'Not in this book.'),
        ...got.found.flatMap(f => { const head = f.chapter !== last && f.chapter; last = f.chapter; return [head && h('h4', {}, head), h('button', { type: 'button', onclick: () => go(f, { length: f.length }) }, h('span', {}, f.before, h('mark', {}, f.hit), f.after))].filter(Boolean); }));
    };
    body = h('div', { class: 'seek' }, h('label', {}, icon('search'), input), found);
    if (view.sought) look(view.sought);
    setTimeout(() => { input.focus(); input.select(); });
  }
  view.side.replaceChildren(h('header', {}, tabs), body);
  if (tab === 'contents') view.side.querySelector('[aria-current]')?.scrollIntoView({ block: 'center' });
}
function find(text) { view.sought = text; if (view.side.hidden) toggleSide('search'); else side('search'); }

// -- clicking on the page --------------------------------------------------------------------------
function click(e, doc, p) {
  const a = e.target.closest?.('a');
  if (a) return follow(e, a, doc, p);
  if (doc.getSelection()?.toString()) return;
  const x = e.clientX, on = p.shown?.findLast(({ range }) => [...range.getClientRects()].some(r => x >= r.left && x <= r.right && e.clientY >= r.top && e.clientY <= r.bottom));
  if (on) return openMark(on.m);
  const pic = e.target.closest?.('img, image');
  if (pic && pic.getBoundingClientRect().width > 60) return enlarge(pic.currentSrc || pic.src || new URL(pic.getAttribute('href') || pic.getAttributeNS('http://www.w3.org/1999/xlink', 'href'), doc.baseURI).href, pic.getAttribute('alt'));
  if (view.wasOpen) { view.wasOpen = false; return; }
  if (!view.side.hidden && innerWidth < 1100) return toggleSide(view.tab);
  if (view.scrolls) return bars();
  const share = x / frame.clientWidth;
  if (share < .3) turn(book.rtl ? 1 : -1); else if (share > .7) turn(book.rtl ? -1 : 1); else if (box.classList.contains('awake')) box.classList.remove('awake'); else wake(5000);
}
async function follow(e, a, doc, p) {
  e.preventDefault();
  const href = a.getAttribute('href') ?? a.getAttributeNS('http://www.w3.org/1999/xlink', 'href');
  if (href === null || !URL.canParse(href, doc.baseURI)) return;
  const url = new URL(href, doc.baseURI), i = book.spine.findIndex(s => new URL(s, location.href).pathname === url.pathname && url.origin === location.origin);
  if (i < 0) { if (/^(https?|mailto):$/.test(url.protocol) && url.origin !== location.origin && confirm(`Open this link in your browser?\n\n${url.href}`)) openOutside(url.href); return; }
  const fragment = decodeURIComponent(url.hash.slice(1)), go = () => { remember(); show(i, { fragment }).catch(fail); };
  // The number of a footnote shows the note where it is. Everything else goes there.
  const says = a.textContent.trim(), kind = a.getAttributeNS('http://www.idpf.org/2007/ops', 'type') || a.getAttribute('role') || '';
  if (!fragment || !(/noteref/.test(kind) || /^[[(]?(\d{1,4}|[*\u2020\u2021\u00a7]+|[ivx]{1,5}|[a-z])[\])]?\.?$/i.test(says))) return go();
  const range = doc.createRange(); range.selectNodeContents(a);
  try {
    const there = i === p.spine ? doc : new DOMParser().parseFromString(await (await fetch(book.spine[i])).text(), 'application/xhtml+xml');
    let el = there.getElementById(fragment);
    if (el && !el.textContent.trim().replace(/^[\W\d]+$/, '')) el = el.closest('p, li, aside, div, dd, td') || el.parentElement;
    else if (el && /^(a|span|sup|b|i)$/i.test(el.localName)) el = el.closest('p, li, aside, dd, td, div') || el;
    const text = el?.textContent.replace(/\s+/g, ' ').trim().replace(/[\u21a9\ufe0e\u2191\s]+$/, '');
    if (!text || text.length > 1800 || text.length < says.length + 3) return go();
    beside(range, 'means', h('p', {}, text), h('button', { type: 'button', class: 'link', onclick: () => { shut(); go(); } }, 'Go to the note'));
  } catch { go(); }
}
function enlarge(src, alt) {
  const pic = h('img', { src, alt: alt || '', draggable: 'false' }), close = () => { layer.remove(); focusPage(); }, layer = h('div', { class: 'large', role: 'dialog', 'aria-label': alt || 'Picture', tabindex: -1, onclick: close, onkeydown: e => { e.stopPropagation(); if (['Escape', 'Enter', ' '].includes(e.key)) { e.preventDefault(); close(); } } }, pic);
  let size = 1;
  layer.addEventListener('wheel', e => { e.preventDefault(); size = Math.max(1, Math.min(6, size * (e.deltaY < 0 ? 1.15 : .87))); const r = pic.getBoundingClientRect(); if (size > 1) pic.style.transformOrigin = `${Math.max(0, Math.min(100, 100 * (e.clientX - r.left) / r.width))}% ${Math.max(0, Math.min(100, 100 * (e.clientY - r.top) / r.height))}%`; pic.style.transform = `scale(${size})`; }, { passive: false });
  box.append(layer); layer.focus();
}

// -- the end of the book ---------------------------------------------------------------------------
async function ending() {
  if (box.querySelector('.ending')) return;
  save(true);
  const b = book.book, close = () => { layer.remove(); focusPage(); }, stars = h('div', { class: 'stars', role: 'group', 'aria-label': 'Your rating' }), next = h('div', { class: 'next' });
  let gave = b.rating || 0;
  const rate = () => stars.replaceChildren(...[1, 2, 3, 4, 5].map(n => h('button', { type: 'button', 'aria-label': `${n} ${n === 1 ? 'star' : 'stars'}`, 'aria-pressed': String(gave >= n), onclick: async () => { gave = gave === n ? 0 : n; rate(); try { await api(`/api/books/${id}`, { method: 'PATCH', json: { rating: gave } }); } catch (e) { fail(e); } } }, icon('star'))));
  rate();
  const layer = h('div', { class: 'ending', role: 'dialog', 'aria-label': 'You finished it', tabindex: -1, onclick: e => { if (e.target === layer) close(); } }, h('div', {}, coverOf(b, true), h('p', { class: 'dim' }, 'You finished'), h('h2', {}, b.title), stars, h('div', { class: 'line' }, h('button', { type: 'button', class: 'primary', onclick: leave }, 'Back to the library'), h('button', { type: 'button', onclick: close }, 'Stay here')), next));
  box.append(layer); layer.focus();
  try {
    const { books, parts } = await api('/api/reading'), by = new Map(books.map(x => [x.id, x])), mine = parts.filter(p => p.id && p.ids.includes(id)).flatMap(p => p.ids), rest = [...mine, ...parts.filter(p => ['reading', 'want'].includes(p.key)).flatMap(p => p.ids)];
    const to = rest.map(i => by.get(i)).find(x => x && x.id !== id && x.status !== 'read' && !x.formats.every(f => f.drm));
    if (to) next.replaceChildren(h('span', { class: 'dim' }, 'Next on your list'), h('button', { type: 'button', onclick: async () => { const closed = onclose; onclose = null; leave(); await openReader(to.id, closed).catch(fail); } }, coverOf(to), h('b', {}, to.title)));
  } catch { /* it is only an offer */ }
}

// -- the mouse wheel, the keyboard and the window --------------------------------------------------
let wheelAt = 0;
function wheel(e) { if (view?.scrolls) { visiting = false; push = 0; return; } if (Math.abs(e.deltaY) < 8 || Date.now() - wheelAt < 260) return; wheelAt = Date.now(); turn(e.deltaY > 0 ? 1 : -1); }
export function keys(e) {
  if (box.hidden || e.defaultPrevented) return;
  const key = e.key.length === 1 ? e.key.toLowerCase() : e.key, held = e.ctrlKey || e.metaKey;
  if (key === 'Escape') {
    e.preventDefault();
    if (!view) return leave();
    const over = box.querySelector('.large, .ending');
    if (over) { over.remove(); return focusPage(); }
    if (!view.card.hidden) return shut();
    if (!view.aa.hidden) { view.aa.hidden = true; return; }
    return view.side.hidden ? leave() : toggleSide(view.tab);
  }
  if (!view || /^(INPUT|TEXTAREA)$/.test(e.target.tagName) && e.target.type !== 'range') return;
  if (held && key === 'f') { e.preventDefault(); return view.side.hidden || view.tab !== 'search' ? toggleSide('search') : view.side.querySelector('input').focus(); }
  if (held || e.altKey || box.querySelector('.ending, .large')) return;
  const onButton = e.target.tagName === 'BUTTON', by = { ArrowRight: book.rtl ? -1 : 1, ArrowLeft: book.rtl ? 1 : -1, PageDown: 1, PageUp: -1, ArrowDown: 1, ArrowUp: -1, ' ': onButton ? 0 : e.shiftKey ? -1 : 1 }[e.key];
  const line = view.scrolls && { ArrowDown: 1, ArrowUp: -1 }[e.key];
  const run = line ? () => glide(line * 90) : by ? () => turn(by) : { t: () => toggleSide('contents'), h: () => toggleSide('marks'), b: ribbon, p: () => { const b = view.top.querySelector('.leaves'); if (!b.hidden) b.click(); }, s: () => view.top.querySelector('.roller').click(), '[': () => chapterStep(-1), ']': () => chapterStep(1), '+': () => tune('size', Math.min(40, prefs.size + 1)), '=': () => tune('size', Math.min(40, prefs.size + 1)), '-': () => tune('size', Math.max(12, prefs.size - 1)), Home: () => { remember(); show(0); } }[key];
  if (run) { e.preventDefault(); run(); }
}
let resizing;
addEventListener('resize', () => { clearTimeout(resizing); resizing = setTimeout(() => !box.hidden && restyle(), 120); });
addEventListener('pagehide', () => !box.hidden && save(true));
