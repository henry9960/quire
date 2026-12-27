import { first, on } from './ideas.js';
export const mac = /^Mac/.test(navigator.platform);
// Links to other sites belong in the person's own browser. The Mac's window opens only those that come from a link.
export function openOutside(url) {
  if (mac) h('a', { href: url, target: '_blank', rel: 'noopener noreferrer' }).click();
  else window.open(url, '_blank', 'noopener');
}
// Small building blocks. Book data only ever reaches the page as text, never as HTML.
export function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className = v;
    else if (k === 'value') el.value = v;
    else if (k === 'style') for (const [name, x] of Object.entries(v)) { if (name.startsWith('--')) el.style.setProperty(name, x); else el.style[name] = x; }
    else el.setAttribute(k, v === true ? '' : v);
  }
  el.append(...kids.flat(3).filter(k => k !== null && k !== undefined && k !== false && k !== ''));
  return el;
}

export function icon(name) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg'), use = document.createElementNS(ns, 'use');
  use.setAttribute('href', `#i-${name}`);
  svg.setAttribute('aria-hidden', 'true');
  svg.append(use);
  return svg;
}

// Kept with the library, because the page's own storage starts empty each time.
export const prefs = { view: {}, reader: {} };
export async function loadPrefs() {
  try { const found = (await api('/api/prefs')).prefs; for (const k of Object.keys(prefs)) Object.assign(prefs[k], found[k]); } catch { /* start with the usual settings */ }
}
export const savePrefs = () => api('/api/prefs', { method: 'PUT', json: { prefs } }).catch(() => {});

export async function api(path, { method = 'GET', json, form, signal, keepalive } = {}) {
  let res;
  try {
    res = await fetch(path, {
      method, signal, keepalive, headers: { 'X-Quire': '1', ...(json !== undefined && { 'Content-Type': 'application/json' }) },
      body: json !== undefined ? JSON.stringify(json) : form,
    });
  } catch (e) {
    if (e.name === 'AbortError') throw e;
    throw new Error('Quire has stopped running. Start it again to continue.');
  }
  const data = (res.headers.get('content-type') || '').includes('json') ? await res.json() : {};
  if (!res.ok) throw new Error(data.error || (res.status === 403 ? 'This window has expired. Start Quire again.' : `The request failed (${res.status}).`));
  return data;
}

export const size = n => {
  for (const u of ['bytes', 'KB', 'MB', 'GB', 'TB']) {
    if (n < 1024 || u === 'TB') return `${u === 'bytes' || n >= 100 ? Math.round(n) : n.toFixed(1)} ${u}`;
    n /= 1024;
  }
};
export const plural = (n, one, many = one + 's') => `${n.toLocaleString()} ${n === 1 ? one : many}`;

export function toast(text, { action, run, sticky, list } = {}) {
  const close = () => el.remove();
  const el = h('div', { class: 'toast' },
    h('div', { class: 'row-of' }, h('span', {}, text),
      h('span', { class: 'row-of' }, action && h('button', { onclick: () => { close(); run(); } }, action),
        h('button', { onclick: close, 'aria-label': 'Dismiss' }, 'Close'))),
    list?.length ? h('ul', {}, list.map(t => h('li', {}, t))) : null);
  const box = document.querySelector('#toasts');
  for (const old of box.querySelectorAll('.toast')) if (old.textContent === el.textContent) old.remove();
  box.append(el);
  if (!sticky && !list?.length) {
    let timer;
    const wait = ms => { clearTimeout(timer); timer = setTimeout(close, ms); };
    for (const on of ['pointerenter', 'focusin']) el.addEventListener(on, () => clearTimeout(timer));
    for (const off of ['pointerleave', 'focusout']) el.addEventListener(off, () => wait(5000));
    wait(action ? 15000 : 5000);
  }
  return el;
}

export const fail = e => { if (e.name !== 'AbortError') toast(e.message, { sticky: true }); };

// A modal form. onsave may throw: the message appears in the dialog and it stays open.
export function dialog(title, body, { save = 'Save', onsave, left, cancel = 'Cancel', wide, quiet } = {}) {
  const error = h('p', { class: 'error', role: 'alert' });
  const ok = onsave && h('button', { class: quiet ? '' : 'primary', type: 'submit' }, save);
  const el = h('dialog', { 'aria-label': title, style: wide ? { width: 'min(720px, calc(100vw - 32px))' } : {} },
    h('form', {
      onsubmit: async e => {
        e.preventDefault();
        if (!onsave) return el.close();
        ok.disabled = true; error.textContent = '';
        try { if (await onsave() !== false) el.close(); } catch (x) { error.textContent = x.message; } finally { ok.disabled = false; }
      },
    }, h('h2', {}, title), h('div', { class: 'in' }, body), error,
    h('footer', {}, left && h('div', { class: 'left row-of' }, left), h('button', { type: 'button', class: ok ? 'plain' : '', onclick: () => el.close() }, cancel), ok)));
  el.addEventListener('close', () => el.remove());
  if (onsave) {
    let changed = false;
    el.addEventListener('input', () => { changed = true; });
    el.addEventListener('cancel', e => { if (changed && e.target === el) { e.preventDefault(); changed = false; error.textContent = 'Your changes aren\u2019t saved. Close again to drop them.'; } });
  }
  // A press that starts and ends outside closes it, as Escape does.
  let away = false;
  const outside = e => { const r = el.getBoundingClientRect(); return e.target === el && (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom); };
  el.addEventListener('pointerdown', e => { away = outside(e) && !el.querySelector('select:open'); });
  el.addEventListener('click', e => { if (away && outside(e)) { if (el.requestClose) el.requestClose(); else el.close(); } });
  document.body.append(el);
  el.showModal();
  (el.querySelector('.in button.primary') || el.querySelector('.in input:not([hidden]), .in select, footer .primary, footer button'))?.focus();
  return el;
}

// Buttons put away behind one small one.
export function menu(label, items) {
  const box = h('div', { class: 'menu', popover: 'auto', onclick: e => { if (e.target.closest('button')) box.hidePopover(); } }, items);
  const open = h('button', { type: 'button', class: 'icon', 'aria-label': label, title: label }, icon('more'));
  open.popoverTargetElement = box;
  return [open, box];
}

// A line in a book's details.
export const fact = (label, value) => h('div', { class: 'fact' }, h('span', { class: 'k' }, label), typeof value === 'string' ? h('p', { class: 'hint' }, value) : value);
export const field = (label, input, hint) => h('label', { class: 'field' }, h('span', {}, label), input, hint && h('small', { class: 'hint' }, hint));

// Tints from the palette for books without a cover: [fill, text].
const CLOTH = [['#1b3452', '#a9d0ff'], ['#24402e', '#a4dfb8'], ['#43351f', '#efd09a'], ['#4d2c28', '#f6b8ac'], ['#3a3a3a', '#d6d6d6']];
export function coverOf(book, large) {
  if (book.cover) return h('img', { class: 'cover', src: `/${large ? 'cover' : 'thumb'}/${book.id}?v=${book.art}`, alt: '', loading: large ? 'eager' : 'lazy', decoding: 'sync', draggable: 'false' });
  const drawn = first('cover', book, large);
  if (drawn) return drawn;
  let n = 0;
  for (const c of book.title) n = (n * 31 + c.codePointAt(0)) >>> 0;
  const [background, color] = CLOTH[n % CLOTH.length];
  return h('div', { class: 'cloth', style: { background, color } }, h('span', {}, book.title.slice(0, 90)), h('i', {}, (book.authors[0] || '').slice(0, 50)));
}

// Descriptions often arrive as HTML. Parsing in an inert document and keeping the text runs nothing.
export function plain(html) {
  html = html.slice(0, 60000).replace(/[\t \u00a0]+/g, ' ');
  if (!/[<&]/.test(html)) return html;
  const doc = new DOMParser().parseFromString(html.replace(/<(\/p|\/div|\/li|br\s*\/?)>/gi, '\n$&'), 'text/html');
  doc.querySelectorAll('script,style').forEach(e => e.remove());
  return doc.body.textContent.replace(/[ \t]+/g, ' ').replace(/\s*\n\s*\n\s*/g, '\n\n').trim();
}

// An author's initial in a circle, always the same colour for the same name.
export const face = name => on('faces') && name && h('span', { class: `face f${[...name].reduce((n, c) => (n * 31 + c.codePointAt(0)) >>> 0, 7) % 6}`, 'aria-hidden': 'true' }, [...name.trim()][0].toUpperCase());

// What is too wide for its row runs off to the side, fades out there, and is pulled along with the mouse, or swiped.
export function sideways(row) {
  row.classList.add('sideways');
  const edges = () => { row.classList.toggle('before', row.scrollLeft > 1); row.classList.toggle('after', row.scrollLeft < row.scrollWidth - row.clientWidth - 1); };
  row.addEventListener('scroll', edges, { passive: true });
  row.addEventListener('dragstart', e => { if (row.scrollWidth > row.clientWidth) e.preventDefault(); });
  row.addEventListener('focusin', e => e.target.scrollIntoView({ block: 'nearest', inline: 'nearest' }));
  row.addEventListener('pointerdown', e => {
    if (e.button || e.pointerType !== 'mouse' || row.scrollWidth <= row.clientWidth) return;
    const start = e.clientX, from = row.scrollLeft, over = new AbortController();
    let pulled = false;
    addEventListener('pointermove', m => {
      if (!pulled && Math.abs(m.clientX - start) < 5) return;
      if (!pulled) { pulled = true; row.setPointerCapture(e.pointerId); row.classList.add('held'); }
      row.scrollLeft = from - (m.clientX - start);
    }, { signal: over.signal });
    const end = () => {
      over.abort(); row.classList.remove('held');
      if (!pulled) return;
      const stop = c => { c.preventDefault(); c.stopPropagation(); };  // letting go isn't a click on what is under the mouse
      row.addEventListener('click', stop, { capture: true, once: true });
      setTimeout(() => row.removeEventListener('click', stop, { capture: true }));
    };
    for (const type of ['pointerup', 'pointercancel']) addEventListener(type, end, { signal: over.signal });
  });
  new ResizeObserver(edges).observe(row);
  return row;
}

// A Mac before macOS 26 can't place a menu beside its button by style alone.
if (globalThis.CSS && !CSS.supports('position-area', 'bottom')) document.addEventListener('toggle', e => {
  const box = e.target, from = e.newState === 'open' && [...document.querySelectorAll('button')].find(b => b.popoverTargetElement === box);
  if (!from) return;
  const at = from.getBoundingClientRect(), up = at.bottom + box.offsetHeight + 12 > innerHeight && at.top > box.offsetHeight;
  Object.assign(box.style, { position: 'fixed', inset: 'auto', margin: 0, left: `${Math.max(8, Math.min(at.right - box.offsetWidth, innerWidth - box.offsetWidth - 8))}px`, top: `${up ? at.top - box.offsetHeight - 6 : at.bottom + 6}px` });
}, true);
