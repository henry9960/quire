// How a folder moves when somebody reaches for it, how its books come onto the page, and the symbol on it.
import { symbol, symbolFor } from './symbols.js';
import { h } from './ui.js';

const still = matchMedia('(prefers-reduced-motion: reduce)');
const EASE = 'cubic-bezier(.22, 1, .36, 1)', SPRING = 'cubic-bezier(.3, 1.3, .45, 1)';

// -- hovering --
// Where the covers are, [x, y, turn], in a folder that is shut and in one that is open. By how many there are.
const SHUT = { 2: [[-36, -8, -11], [36, 0, 8]], 3: [[-49, 8, -11], [1, -5, -3], [50, 10, 10]] };
const OPEN = { 2: [[-39, -23, -14], [40, -15, 11]], 3: [[-53, -8, -15], [1, -23, 1], [54, -6, 15]] };
const sin = Math.sin;
// It opens and keeps still, and its covers drift as one in the light that comes out of it. This says where things should be at a
// moment, and springs take them there, so that nothing jumps, whenever the mouse comes or goes. t: seconds since it began; n: how many covers.
const pose = (t, n) => ({ folder: { y: -3 }, front: 26, glow: 1, sheet: i => { const [x, y, r] = OPEN[n][i]; return { x: x + 2.5 * sin(t * .8), y: y - 4 + 3 * sin(t * 1.1), r: r * .85 + 1.6 * sin(t * .8) }; } });
// How tightly each part follows, and how quickly it comes to rest.
const FOLLOW = { folder: [95, 21.7], front: [130, 20], sheet: [125, 21.7], glow: [55, 20] };
const REST = { folder: { x: 0, y: 0, rx: 0, ry: 0, r: 0, s: 1 }, front: { a: 0 }, glow: { a: 0 } };

function float(el) {
  const folder = el.querySelector('.folder3d'), front = el.querySelector('.front'), sheets = [...el.querySelectorAll('.sheet')], n = sheets.length;
  if (!SHUT[n]) return;
  const parts = { folder: { ...REST.folder }, front: { a: 0 }, glow: { a: 0 } }, speeds = {};
  sheets.forEach((_, i) => { const [x, y, r] = SHUT[n][i]; parts[i] = { x, y, r, s: 1 }; });
  for (const k in parts) speeds[k] = Object.fromEntries(Object.keys(parts[k]).map(j => [j, 0]));
  let frame = 0, last = 0, began = 0, was = false, pressed = false;
  const step = now => {
    if (!el.isConnected) { frame = 0; return; }
    const wanted = el.matches(':hover, .over, :has(:focus-visible)');
    if (wanted && !was) began = now;
    was = wanted;
    const to = wanted ? pose((now - began) / 1000, n) : {};
    const aims = { folder: { ...REST.folder, ...to.folder, s: pressed ? .94 : 1 }, front: { a: to.front || 0 }, glow: { a: to.glow || 0 } };
    sheets.forEach((_, i) => { const [x, y, r] = SHUT[n][i], a = to.sheet?.(i); aims[i] = { s: 1, ...(a || { x, y, r }) }; });
    let left = Math.min(.05, (now - last) / 1000), moving = wanted; last = now;
    for (; left > 0; left -= 1 / 120) {
      const dt = Math.min(left, 1 / 120);
      for (const k in aims) { const [pull, drag] = FOLLOW[k] || FOLLOW.sheet; for (const j in aims[k]) { const v = speeds[k][j] += ((aims[k][j] - parts[k][j]) * pull - speeds[k][j] * drag) * dt; parts[k][j] += v * dt; } }
    }
    for (const k in aims) for (const j in aims[k]) { const fine = j === 's' || k === 'glow' ? .004 : .06; if (Math.abs(aims[k][j] - parts[k][j]) > fine || Math.abs(speeds[k][j]) > fine * 8) moving = true; }
    if (!moving) { frame = 0; el.classList.remove('live'); for (const s of [folder, front, ...sheets]) s.style.transform = ''; return; }
    const f = parts.folder, high = Math.max(0, -f.y);
    folder.style.transform = `perspective(900px) translate(${f.x}px, ${f.y}px) rotateX(${f.rx}deg) rotateY(${f.ry}deg) rotate(${f.r}deg) scale(${f.s})`;
    folder.style.setProperty('--dark', .28 + Math.min(high, 5) * .03 - Math.max(0, high - 5) * .018); folder.style.setProperty('--under', `${high * 1.25}px`); folder.style.setProperty('--wide-by', 1.02 - high * .012);
    folder.style.setProperty('--lit', Math.max(0, parts.glow.a));
    front.style.transform = `rotateX(${-parts.front.a}deg)`;
    sheets.forEach((s, i) => { const p = parts[i]; s.style.transform = `translate(${p.x}px, ${p.y}px) rotate(${p.r}deg) scale(${p.s})`; });
    frame = requestAnimationFrame(step);
  };
  const wake = () => { if (frame || still.matches) return; el.classList.add('live'); last = performance.now(); frame = requestAnimationFrame(step); };
  for (const type of ['pointerenter', 'pointermove', 'focusin', 'dragenter']) el.addEventListener(type, wake);
  el.addEventListener('pointerdown', () => { pressed = true; addEventListener('pointerup', () => { pressed = false; }, { once: true }); });
}

// -- the symbol --
function draw(el, c) {
  const front = el.querySelector('.front');
  if (!front || el.classList.contains('zip')) return;
  front.querySelector('.written').before(h('span', { class: 'symbol' }, symbol(c.symbol || symbolFor(c.name))));
}

export function lively(el, c) {
  draw(el, c); float(el);
  el.addEventListener('drop', () => { dropped = c.id; });
  return el;
}

// -- the books coming onto the page --
// where the covers were when a folder was opened, the folder that is open, the one just given a book, and the covers on the page about to go
let left = null, inside = null, dropped = null, going = [];
// Where a cover is, with how far it is turned: the box around a turned cover is bigger than the cover.
function placeOf(el) {
  const r = el.getBoundingClientRect(), m = new DOMMatrixReadOnly(getComputedStyle(el).transform);
  return { x: r.left + r.width / 2, y: r.top + r.height / 2, wide: el.offsetWidth * Math.hypot(m.a, m.b), turn: Math.atan2(m.b, m.a) * 180 / Math.PI };
}
export const leaving = tile => { left = { at: performance.now(), covers: new Map([...tile.querySelectorAll('.book[data-book]')].map(s => [s.dataset.book, placeOf(s)])) }; };

function fly(content, covers) {
  const order = [...covers.keys()];
  let others = 0;
  for (const card of [...content.querySelectorAll('.card')].slice(0, 60)) {
    const from = covers.get(card.dataset.id), frame = card.querySelector('.frame');
    if (!from) { card.animate([{ opacity: 0, transform: 'translateY(16px)' }, {}], { duration: 380, delay: 90 + 25 * Math.min(others++, 14), easing: EASE, fill: 'backwards' }); continue; }
    card.style.contentVisibility = 'visible'; card.style.zIndex = 3;  // or the cover would be cut off at the card's edge
    const r = frame.getBoundingClientRect(), start = `translate(${from.x - r.left - r.width / 2}px, ${from.y - r.top - r.height / 2}px) rotate(${from.turn}deg) scale(${from.wide / r.width})`;
    frame.animate([{ transform: start }, {}], { duration: 560, delay: 30 * order.indexOf(card.dataset.id), easing: SPRING, fill: 'backwards' }).finished.catch(() => {}).then(() => { card.style.contentVisibility = card.style.zIndex = ''; });
    for (const words of card.querySelectorAll('h3, p')) words.animate([{ opacity: 0 }, {}], { duration: 300, delay: 220, fill: 'backwards' });
  }
}

// Called before the page is drawn again: the covers in sight, with a copy of each, in case they go back into their folder.
export function packing(content) {
  going = [...content.querySelectorAll(':scope > .grid > .card')].slice(0, 40).flatMap(card => {
    const cover = card.querySelector('.frame > :is(.cover, .cloth)'), r = cover?.getBoundingClientRect();
    if (!r || !r.width || r.bottom < 60 || r.top > innerHeight) return [];
    const copy = cover.cloneNode(true);
    if (copy.tagName === 'IMG') { copy.loading = 'eager'; copy.decoding = 'sync'; }
    return [{ id: card.dataset.id, copy, x: r.left, y: r.top, wide: r.width, high: r.height }];
  });
}
// The other way round from fly: each cover flies to its place above the open folder and drops in, and the rest slip in behind them.
const ABOVE = 40;  // how far over its place a cover arrives; the row of folders has room for that and no more
function pack(content, folder, covers) {
  const front = folder.querySelector('.front'), mouth = front.getBoundingClientRect(), sheets = new Map([...folder.querySelectorAll('.sheet.book')].map(s => [s.dataset.book, s]));
  let n = 0;
  // Those that show in the folder go last, on top of the others.
  for (const c of covers.sort((a, b) => sheets.has(a.id) - sheets.has(b.id)).slice(-12)) {
    const sheet = sheets.get(c.id), delay = 28 * n++, to = sheet ? placeOf(sheet) : { x: mouth.left + mouth.width / 2, y: mouth.top + 14, wide: 54, turn: 0 };
    const size = to.wide / c.wide, x = to.x - c.x - c.wide / 2, y = to.y - ABOVE - c.y - c.high / 2, hidden = Math.max(0, Math.min(90, 100 * (to.y - ABOVE + c.high * size / 2 - mouth.top) / (c.high * size)));
    const ghost = h('div', { class: 'flying', 'aria-hidden': 'true', style: { left: `${c.x}px`, top: `${c.y}px`, width: `${c.wide}px`, height: `${c.high}px` } }, c.copy);
    document.body.append(ghost);
    // It goes behind the front of the folder, so what would show in front of that is cut off as it arrives.
    ghost.animate([{ transform: 'none', clipPath: 'inset(0)', opacity: 1 }, { clipPath: 'inset(0)', opacity: 1, offset: .7 }, { transform: `translate(${x}px, ${y}px) rotate(${to.turn}deg) scale(${size})`, clipPath: `inset(0 0 ${hidden}% 0)`, opacity: sheet ? 1 : 0 }],
      { duration: 430, delay, easing: 'cubic-bezier(.45, .05, .25, 1)', fill: 'both' }).finished.catch(() => {}).then(() => ghost.remove());
    const there = sheet && getComputedStyle(sheet).transform;
    sheet?.animate([{ opacity: 0, transform: `translateY(${-ABOVE}px) ${there}` }, { opacity: 1, transform: `translateY(${-ABOVE}px) ${there}`, offset: .01 }, { transform: there }], { duration: 300, delay: 425 + delay, easing: 'cubic-bezier(.5, 0, .3, 1)', fill: 'backwards' });
  }
  const until = 430 + 28 * n;
  front.animate([{ transform: 'rotateX(-34deg)' }, { transform: 'rotateX(-34deg)', offset: until / (until + 520), easing: SPRING }, {}], { duration: until + 520, fill: 'backwards' });
  for (const card of [...content.querySelectorAll('.card')].slice(0, 60)) card.animate([{ opacity: 0 }, {}], { duration: 300, delay: 170, fill: 'backwards' });
}

// Called when the page has been drawn: the covers come out of the folder that was opened, and going back shuts it again.
export function arrive(content, now) {
  const from = left && performance.now() - left.at < 2500 ? left.covers : null, was = inside, given = dropped;
  const home = going;
  left = dropped = null; going = []; inside = now;
  if (still.matches) return;
  if (from && now !== null) fly(content, from);
  const id = given ?? (now === null || !from ? was : null), folder = id !== null && id !== now && content.querySelector(`[data-category="${id}"]`);
  if (!folder) return;
  // Once the page is where it will stay.
  if (given === null && home.length && folder.querySelector('.front') && !folder.classList.contains('zip')) return queueMicrotask(() => pack(content, folder, home));
  folder.querySelector('.front')?.animate([{ transform: 'rotateX(-34deg)' }, {}], { duration: 620, delay: 60, easing: SPRING, fill: 'backwards' });
  folder.querySelectorAll('.sheet').forEach((s, i) => { const there = getComputedStyle(s).transform; s.animate([{ transform: `translateY(-34px) ${there === 'none' ? '' : there}` }, {}], { duration: 460, delay: 40 * i, easing: EASE, fill: 'backwards' }); });
  if (given !== null) folder.querySelector('.folder3d')?.animate([{ transform: 'none' }, { transform: 'scale(1.09, .9)', offset: .3 }, { transform: 'scale(.96, 1.06)', offset: .6 }, { transform: 'none' }], { duration: 480, delay: 240, easing: 'ease-out' });
}
