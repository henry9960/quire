import { api, fail, h, icon, openOutside, prefs as kept, savePrefs, toast } from './ui.js';

const box = document.querySelector('#reader');
const prefs = kept.reader;
let book, id, at, frame, view, timer, onclose, back, visiting, loading = 0;

// `to` opens it at a highlight: {spine, letters, length}, {percent} or {page}.
export async function openReader(bookId, closed, to) {
  prefs.size = Math.min(36, Math.max(12, +prefs.size || 19));
  if (!['dark', 'sepia', 'light'].includes(prefs.theme)) prefs.theme = 'dark';
  const info = await api(`/api/read/${bookId}`);
  book = info; id = bookId; onclose = closed; back = document.activeElement; visiting = !!to;
  box.hidden = false;
  document.querySelector('#app').inert = true;
  if (info.kind === 'pdf') return drawPdf(to);
  let sum = 0;
  book.starts = book.sizes.map(s => (sum += s) - s);
  book.total = sum || 1;
  draw(to);
  const again = info.position?.percent >= 100; // finished, so this is another reading
  const here = info.position, there = info.kindle;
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

export const readerOpen = () => !box.hidden;

function leave() {
  save(true);
  loading++;
  box.hidden = true; box.replaceChildren(); view = null;
  document.querySelector('#app').inert = false;
  if (back?.isConnected) back.focus();
  onclose?.();
}

function drawPdf(to) {
  box.className = prefs.theme;
  box.replaceChildren(
    h('header', {}, h('button', { onclick: leave, class: 'row-of' }, icon('back'), to?.from || 'Library'), h('b', {}, book.title)),
    h('div', { class: 'stage pdf' }, h('span'), h('iframe', { src: book.url + (to?.page ? `#page=${to.page}` : ''), title: book.title }), h('span')), h('span'));
  book.pdf = true;
}

function draw(to) {
  frame = h('iframe', { title: book.title, sandbox: 'allow-same-origin' });
  const toc = h('nav', { class: 'toc', hidden: true, 'aria-label': 'Contents' }, book.toc.map(t =>
    h('button', { style: { paddingLeft: `${12 + t.depth * 16}px` }, 'data-spine': t.spine, 'data-fragment': t.fragment, onclick: () => { toc.hidden = true; remember(); show(t.spine, { fragment: t.fragment }).catch(fail); } }, t.title)));
  const slider = h('input', { type: 'range', min: 0, max: 1000, step: 1, 'aria-label': 'Position in book', onchange: e => { visiting = false; goTo(e.target.value / 1000); } });
  box.replaceChildren(
    h('header', {},
      h('button', { onclick: leave, class: 'row-of' }, icon('back'), to?.from || 'Library'),
      h('button', { class: 'contents', onclick: () => { toc.hidden = !toc.hidden; const now = toc.querySelector('[aria-current=true]') || toc.firstChild; if (!toc.hidden) { now?.scrollIntoView({ block: 'center' }); now?.focus(); } }, disabled: !book.toc.length }, 'Contents'),
      h('button', { class: 'return', hidden: true, onclick: () => { const to = view.trail.pop(); visiting = false; if (to) show(to.spine, to).catch(fail); } }, 'Go back'),
      h('b', {}, book.title),
      h('button', { onclick: () => tune('size', Math.max(12, prefs.size - 1)), 'aria-label': 'Smaller text' }, 'A−'),
      h('button', { onclick: () => tune('size', Math.min(36, prefs.size + 1)), 'aria-label': 'Larger text' }, 'A+'),
      h('div', { class: 'seg', role: 'group', 'aria-label': 'Page colour' }, [['dark', 'Dark'], ['sepia', 'Sepia'], ['light', 'Light']].map(([k, t]) =>
        h('button', { 'data-theme': k, 'aria-pressed': String(prefs.theme === k), onclick: () => tune('theme', k) }, t)))),
    h('div', { class: 'stage' },
      h('button', { class: 'turn', 'aria-label': book.rtl ? 'Next page' : 'Previous page', onclick: () => turn(book.rtl ? 1 : -1) }, icon('back')), frame,
      h('button', { class: 'turn', 'aria-label': book.rtl ? 'Previous page' : 'Next page', onclick: () => turn(book.rtl ? -1 : 1) }, icon('next')), toc),
    h('footer', {}, slider, h('span')));
  box.className = prefs.theme;
  view = { toc, slider, percent: box.querySelector('footer span'), page: 0, pages: 1, trail: [], heads: [], mark: null };
}

function styles() {
  const dark = prefs.theme === 'dark', [bg, fg] = { dark: ['#262626', '#dcdcdc'], sepia: ['#efe6d2', '#3a3024'], light: ['#fafafa', '#1f1f1f'] }[prefs.theme];
  // Lines of about 65 to 70 letters are the easiest to read, whatever the window's size.
  const widest = prefs.size * 34;
  frame.style.maxWidth = `${2 * (widest + 56)}px`;
  const w = frame.clientWidth, two = w > prefs.size * 40 + 112, gap = two ? 56 : Math.max(56, w - widest), col = two ? (w - gap * 2) / 2 : w - gap;
  return `html{font-family:"Sitka Text",Georgia,serif;height:100%!important;overflow:hidden!important;background:${bg}!important;margin:0!important;padding:0!important}
    body{box-sizing:border-box!important;height:100%!important;width:auto!important;max-width:none!important;min-height:0!important;margin:0!important;padding:18px ${gap / 2}px!important;
      column-width:${col}px!important;column-gap:${gap}px!important;column-fill:auto!important;background:${bg}!important;color:${fg}!important;
      font-size:${prefs.size}px!important;line-height:1.55;overflow-wrap:break-word}
    #quire-room{position:absolute!important;top:0;width:1px;height:1px;visibility:hidden}
    img{height:auto!important}
    img,svg,video{max-width:100%!important;max-height:calc(100vh - 40px)!important;object-fit:contain;break-inside:avoid}
    blockquote blockquote blockquote blockquote{margin-left:0!important;margin-right:0!important;padding-left:0!important;padding-right:0!important}
    ::highlight(quire){background-color:${dark ? 'rgba(255,207,92,.3)' : 'rgba(255,205,60,.55)'}}
    pre{white-space:pre-wrap!important} table{max-width:100%}
    ${dark ? '*{color:inherit!important;background-color:transparent!important;border-color:#555!important} a,a *{color:#5aa9ff!important}' : ''}`;
}

async function show(spine, where = {}) {
  const mine = ++loading;
  at = Math.max(0, Math.min(book.spine.length - 1, spine));
  const loaded = new Promise(done => frame.addEventListener('load', done, { once: true }));
  frame.style.visibility = 'hidden';
  // Navigate without leaving entries behind for the Back button.
  frame.contentWindow.location.replace(book.spine[at]);
  await loaded;
  if (mine !== loading || !view) return;
  const doc = frame.contentDocument;
  if (!doc?.body) { frame.style.visibility = ''; return; }
  const style = doc.createElementNS('http://www.w3.org/1999/xhtml', 'style');
  style.id = 'quire-style';
  style.textContent = styles();
  (doc.head || doc.documentElement).append(style);
  doc.addEventListener('keydown', keys);
  doc.addEventListener('click', e => follow(e, doc));
  // A middle click would open the link outside Quire without asking.
  doc.addEventListener('auxclick', e => { if (e.target.closest?.('a')) e.preventDefault(); });
  doc.addEventListener('wheel', wheel, { passive: true });
  for (const kind of ['dragover', 'drop']) doc.addEventListener(kind, e => e.preventDefault());
  await doc.fonts?.ready;
  await Promise.all([...doc.images].filter(i => !i.complete).map(i => new Promise(r => { i.onload = i.onerror = r; setTimeout(r, 3000); })));
  if (mine !== loading || !view) return;
  measure();
  const target = where.fragment && (doc.getElementById(where.fragment) || doc.getElementsByName(where.fragment)[0]);
  if (target) {
    view.page = pageOf(target);
  } else if (where.letters != null) {
    const spot = letter(doc, where.letters);
    view.page = spot ? pageOf(spot) : 0;
    if (spot && where.length) shine(doc, spot, letter(doc, where.letters + where.length - 1));
  } else view.page = where.end ? view.pages - 1 : Math.floor((where.fraction || 0) * view.pages + 1e-6);
  settle();
  frame.style.visibility = '';
}

// The letter that has this many letters and digits before it, counted as sidecar.py does.
function letter(doc, before) {
  const walk = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT, t => t.parentElement.closest('rt, rp') ? NodeFilter.FILTER_SKIP : NodeFilter.FILTER_ACCEPT);
  while (walk.nextNode()) {
    for (const m of walk.currentNode.data.matchAll(/[\p{L}\p{N}]/gu)) {
      if (before-- > 0) continue;
      const r = doc.createRange();
      r.setStart(walk.currentNode, m.index); r.setEnd(walk.currentNode, m.index + m[0].length);
      return r;
    }
  }
  return null;
}

// Marks a highlight's words on the page.
function shine(doc, from, to) {
  const w = doc.defaultView;
  if (!to || !w.CSS?.highlights || !w.Highlight) return;  // an older browser still opens at the right page
  from = from.cloneRange();
  from.setEnd(to.endContainer, to.endOffset);
  w.CSS.highlights.set('quire', new w.Highlight(from));
}

const step = () => frame.clientWidth;
const isRtl = () => frame.contentWindow.getComputedStyle(frame.contentDocument.body).direction === 'rtl';
function measure() {
  const doc = frame.contentDocument;
  view.pages = Math.max(1, Math.ceil((doc.body.scrollWidth - 30) / step()));
  // Reserve room so the final page can scroll all the way into place.
  let room = doc.getElementById('quire-room');
  if (!room) { room = doc.createElementNS('http://www.w3.org/1999/xhtml', 'div'); room.id = 'quire-room'; doc.documentElement.append(room); }
  room.style.left = room.style.right = '';
  room.style[isRtl() ? 'right' : 'left'] = `${view.pages * step() - 1}px`;
  // The page each contents entry of this chapter starts on.
  view.heads = [...view.toc.children].map(b => {
    if (+b.dataset.spine !== at) return +b.dataset.spine < at ? -1 : Infinity;
    const el = b.dataset.fragment && doc.getElementById(b.dataset.fragment);
    return el ? pageOf(el) : 0;
  });
}

const pageOf = what => Math.floor((Math.abs(what.getBoundingClientRect().left + frame.contentWindow.scrollX) + 2) / step());
const remember = () => { visiting = false; view.trail.push({ spine: at, fraction: view.page / view.pages }); if (view.trail.length > 30) view.trail.shift(); };

// The first letter on the page. After the text is laid out again, the page that holds it is shown.
function firstLetter() {
  const doc = frame.contentDocument, left = isRtl() ? step() - 32 : 32;
  for (let y = 24; y < frame.clientHeight; y += 24) {
    const r = doc.caretRangeFromPoint(left, y);
    if (r?.startContainer.nodeType === 3 && r.startContainer.data.trim()) {
      const i = Math.min(r.startOffset, r.startContainer.length - 1);
      r.setStart(r.startContainer, i); r.setEnd(r.startContainer, i + 1);
      if (r.getClientRects().length) return r;
    }
  }
  return null;
}

function settle() {
  view.page = Math.max(0, Math.min(view.pages - 1, view.page));
  frame.contentWindow.scrollTo((isRtl() ? -1 : 1) * view.page * step(), 0);
  const done = percent();
  view.slider.value = done * 10;
  view.percent.textContent = `${Math.round(done)}%`;
  let current = null;
  [...view.toc.children].forEach((b, i) => { b.removeAttribute('aria-current'); if (view.heads[i] <= view.page) current = b; });
  current?.setAttribute('aria-current', 'true');
  view.mark = firstLetter();
  box.querySelector('.return').hidden = !view.trail.length;
  clearTimeout(timer);
  timer = setTimeout(save, 700);
}

const percent = () => {
  if (at === book.spine.length - 1 && view.page === view.pages - 1) return 100;
  return 100 * (book.starts[at] + book.sizes[at] * view.page / view.pages) / book.total;
};

function save(now) {
  clearTimeout(timer);
  if (!view || book.pdf || visiting) return;
  api(`/api/read/${id}/position`, { method: 'PUT', json: { spine: at, fraction: view.page / view.pages, percent: percent() } }).catch(now === true ? () => {} : fail);
}

export function turn(by) {
  if (!view || frame.style.visibility === 'hidden') return;
  visiting = false;
  const next = view.page + by;
  if (next < 0) { if (at > 0) show(at - 1, { end: true }).catch(fail); }
  else if (next >= view.pages) { if (at < book.spine.length - 1) show(at + 1).catch(fail); }
  else { view.page = next; settle(); }
}

function goTo(fraction) {
  const want = fraction * book.total;
  let i = book.starts.length - 1;
  while (i > 0 && book.starts[i] > want) i--;
  return show(i, { fraction: Math.min(.999, (want - book.starts[i]) / Math.max(1, book.sizes[i])) }).catch(fail);
}

function tune(key, value) {
  prefs[key] = value;
  savePrefs();
  box.className = prefs.theme;
  for (const b of box.querySelectorAll('[data-theme]')) b.setAttribute('aria-pressed', String(b.dataset.theme === prefs.theme));
  restyle();
}

function restyle() {
  const style = view && frame.contentDocument?.getElementById('quire-style');
  if (!style) return;
  const fraction = view.page / view.pages, mark = view.mark;
  style.textContent = styles();
  measure();
  view.page = mark ? pageOf(mark) : Math.floor(fraction * view.pages + 1e-6);
  settle();
  view.mark = mark;
}

function follow(e, doc) {
  const a = e.target.closest?.('a');
  if (!a) {
    if (!view.toc.hidden) { view.toc.hidden = true; return; }
    if (doc.getSelection()?.toString()) return;
    const x = e.clientX / frame.clientWidth;
    if (x < .25) turn(book.rtl ? 1 : -1); else if (x > .75) turn(book.rtl ? -1 : 1);
    return;
  }
  e.preventDefault();
  const href = a.getAttribute('href') ?? a.getAttributeNS('http://www.w3.org/1999/xlink', 'href');
  if (href === null || !URL.canParse(href, doc.baseURI)) return;
  const url = new URL(href, doc.baseURI);
  const i = book.spine.findIndex(s => new URL(s, location.href).pathname === url.pathname && url.origin === location.origin);
  if (i >= 0) { remember(); show(i, { fragment: decodeURIComponent(url.hash.slice(1)) }).catch(fail); }
  else if (/^(https?|mailto):$/.test(url.protocol) && url.origin !== location.origin && confirm(`Open this link in your browser?\n\n${url.href}`)) openOutside(url.href);
}

let wheelAt = 0;
function wheel(e) {
  if (Math.abs(e.deltaY) < 8 || Date.now() - wheelAt < 260) return;
  wheelAt = Date.now();
  turn(e.deltaY > 0 ? 1 : -1);
}

export function keys(e) {
  if (box.hidden || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === 'Escape') { if (view && !view.toc.hidden) view.toc.hidden = true; else leave(); return e.preventDefault(); }
  if (!view || e.target.tagName === 'INPUT') return;
  const onButton = e.target.tagName === 'BUTTON';
  const by = { ArrowRight: book.rtl ? -1 : 1, ArrowLeft: book.rtl ? 1 : -1, PageDown: 1, PageUp: -1, ArrowDown: 1, ArrowUp: -1, ' ': onButton ? 0 : e.shiftKey ? -1 : 1 }[e.key];
  if (by) { e.preventDefault(); turn(by); }
}

let resizing;
addEventListener('resize', () => { clearTimeout(resizing); resizing = setTimeout(() => !box.hidden && restyle(), 120); });
addEventListener('pagehide', () => !box.hidden && save(true));
