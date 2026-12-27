// How books get from one place to another: to a new place on the page, into a folder, to the finished ones, and over to the next book in Discover.
// What folders do when they open and shut is in motion.js.
import { h, icon } from './ui.js';

const still = matchMedia('(prefers-reduced-motion: reduce)');
const EASE = 'cubic-bezier(.22, 1, .36, 1)', SPRING = 'cubic-bezier(.3, 1.3, .45, 1)';
const COVER = ':is(.cover, .cloth, .jacket)', done = a => a.finished.catch(() => {});
const seen = el => { const r = el ? el.getBoundingClientRect() : null; return r && r.width && r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth ? r : null; };
// Something at a place on the screen, over everything else.
function over(el, r) {
  const box = h('div', { class: 'moving', 'aria-hidden': 'true', style: { left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px`, height: `${r.height}px` } }, el);
  document.body.append(box);
  return box;
}
function copyOf(el, r = el.getBoundingClientRect()) {
  const copy = el.cloneNode(true); copy.removeAttribute('style');
  for (const i of [copy, ...copy.querySelectorAll('img')]) if (i.tagName === 'IMG') { i.loading = 'eager'; i.decoding = 'sync'; }
  return over(copy, r);
}

// q is what app.js lends: picked() are the books that are selected, open() the one in the panel.
export function moves(q) {
  const content = document.querySelector('#content'), detail = document.querySelector('#detail');
  const coverFor = id => { const own = q.open() === id && detail.querySelector(`.front ${COVER}`); return seen(own) ? own : [...document.querySelectorAll(`#content [data-id="${id}"] ${COVER}`)].find(seen); };

  // Sorting, searching and filtering move the books to their new places.
  // Called before the page is drawn again. Gives what to call after that, or nothing.
  function glide() {
    if (still.matches) return null;
    const were = new Map();
    for (const el of content.querySelectorAll(':scope > .grid > .card')) { const r = el.getBoundingClientRect(); if (r.bottom > -400 && r.top < innerHeight + 400) were.set(el.dataset.id, { r, el }); }
    if (!were.size) return null;
    return () => {
      let fresh = 0, n = 0;
      const now = [...content.querySelectorAll(':scope > .grid > .card')].slice(0, 120), here = new Set(now.map(c => c.dataset.id)), spots = now.map(c => [c, c.getBoundingClientRect()]);  // all measured before any of them moves
      for (const [c, r] of spots) {
        const was = were.get(c.dataset.id)?.r;
        if (r.top > innerHeight && (!was || was.top > innerHeight)) continue;
        if (!was) { c.animate([{ opacity: 0, scale: .9 }, {}], { duration: 340, delay: 90 + 18 * Math.min(fresh++, 14), easing: EASE, fill: 'backwards' }); continue; }
        const x = was.left - r.left, y = was.top - r.top;
        if (Math.abs(x) + Math.abs(y) > 1) c.animate([{ translate: `${x}px ${y}px` }, { translate: '0 0' }], { duration: 560, delay: Math.min(n++, 16) * 9, easing: 'cubic-bezier(.3, 1.12, .4, 1)', fill: 'backwards' });
      }
      for (const [, { r, el }] of [...were].filter(([id, w]) => !here.has(id) && w.r.bottom > 58 && w.r.top < innerHeight).slice(0, 30)) {
        const g = over(el.cloneNode(true), r); g.classList.add('gone');
        done(g.animate([{}, { opacity: 0, scale: .88 }], { duration: 220, easing: 'ease-in', fill: 'forwards' })).then(() => g.remove());
      }
    };
  }

  // Books that are dragged come together under the mouse, and go into the folder one after another.
  let bundle = null;
  document.addEventListener('dragstart', e => {
    const from = !still.matches && e.target.closest?.('#content [data-id]'), first = from && from.querySelector(COVER);
    if (!first || !e.dataTransfer) return;
    const ids = [...q.picked()], covers = ids.map(coverFor).filter(Boolean), rest = covers.filter(c => !from.contains(c)), shown = [first, ...rest].slice(0, 4), mid = (shown.length - 1) / 2;
    const fan = h('div', { class: 'held-books' }, shown.map((c, i) => { const copy = c.cloneNode(true); copy.removeAttribute('style'); copy.loading = 'eager'; return h('span', { style: { transform: `translate(${(i - mid) * 13}px, ${Math.abs(i - mid) * 3}px) rotate(${mid ? (i - mid) * 8 : -4}deg)`, zIndex: shown.length - i } }, copy); }), ids.length > 1 && h('b', {}, String(ids.length)));
    document.body.append(fan); e.dataTransfer.setDragImage(fan, 75, 90); setTimeout(() => fan.remove());
    const cards = covers.map(c => c.closest('[data-id]')).filter(Boolean); bundle = shown;
    for (const c of rest.slice(0, 12)) {
      const r = c.getBoundingClientRect(), g = copyOf(c, r);
      done(g.animate([{ transform: 'none', opacity: 1 }, { transform: `translate(${e.clientX - r.left - r.width / 2}px, ${e.clientY - r.top - r.height / 2}px) rotate(6deg) scale(${70 / r.width})`, opacity: .3 }], { duration: 300, easing: 'cubic-bezier(.5, 0, .2, 1)', fill: 'forwards' })).then(() => g.remove());
    }
    setTimeout(() => { if (bundle) for (const c of cards) c.classList.add('away'); });  // after the browser has taken its picture
  });
  document.addEventListener('dragend', () => { for (const c of document.querySelectorAll('.away')) c.classList.remove('away'); bundle = null; });
  document.addEventListener('drop', e => {
    const to = bundle && e.target.closest?.('.over'); if (!to) return;
    const mouth = (to.querySelector('.front, svg') || to).getBoundingClientRect(), x = mouth.left + mouth.width / 2 - e.clientX, y = mouth.top + Math.min(16, mouth.height / 2) - e.clientY, small = Math.min(1, mouth.width / 110), wide = 60;
    bundle.forEach((c, i) => {
      const g = copyOf(c, { left: e.clientX - wide / 2, top: e.clientY - wide * .75, width: wide, height: wide * 1.5 }), turn = (i - 1) * 8;
      done(g.animate([{ transform: `rotate(${turn}deg)` }, { transform: `translate(${x}px, ${y - 46 * small}px) rotate(${turn / 3}deg) scale(${.9 * small})`, clipPath: 'inset(0)', offset: .6, easing: 'cubic-bezier(.5, 0, .8, .6)' }, { transform: `translate(${x}px, ${y}px) scale(${.8 * small})`, clipPath: 'inset(0 0 70% 0)', opacity: .4 }], { duration: 430, delay: i * 75, easing: EASE, fill: 'both' })).then(() => g.remove());
    });
  }, true);

  // Light passes over a book that is finished, and a green ribbon drops into it. In the reading list it goes over to Completed.
  // Called before the page is drawn again. Gives what to call after that.
  function finishing(ids) {
    if (still.matches) return () => {};
    const were = (content.querySelector('.readings') ? ids.map(coverFor).filter(Boolean) : []).map(c => { const r = c.getBoundingClientRect(); return [copyOf(c, r), r]; });
    return () => {
      const card = content.querySelector('.perm.read');
      if (card && were.length) {
        const pile = (card.querySelector('.pile')?.lastElementChild || card).getBoundingClientRect(), wide = card.querySelector('.pile') ? pile.width : 60;
        were.forEach(([g, r], i) => {
          const x = pile.left + pile.width / 2 - r.left - r.width / 2, y = pile.top + pile.height / 2 - r.top - r.height / 2;
          done(g.animate([{ transform: 'none' }, { transform: `translate(${x * .4}px, ${y * .4 - 30}px) scale(1.04)`, offset: .4 }, { transform: `translate(${x}px, ${y}px) scale(${wide / r.width})` }], { duration: 760, delay: i * 80, easing: 'cubic-bezier(.45, .05, .2, 1)', fill: 'both' })).then(() => { g.remove(); card.classList.add('glows'); setTimeout(() => card.classList.remove('glows'), 900); });
        });
        return;
      }
      for (const [g] of were) g.remove();
      for (const c of ids.slice(0, 12).map(coverFor).filter(Boolean)) {
        const g = over([h('i'), h('span', {}, icon('check'))], c.getBoundingClientRect()); g.classList.add('finished');
        (c.closest('.frame, .front') || c).animate([{ scale: 1 }, { scale: 1.05, offset: .3 }, { scale: 1 }], { duration: 700, easing: SPRING }); setTimeout(() => g.remove(), 2300);
      }
    };
  }

  // Shuffle turns every cover over, and the next book is on its back.
  let turn = 0;
  function flip(shuffle) {
    if (still.matches) return shuffle();
    const mine = ++turn, sight = () => [...content.querySelectorAll('.explore > .pickable > .pic')].map(p => [p, seen(p)]).filter(([, r]) => r).slice(0, 40), had = sight();
    for (const b of document.querySelectorAll('.moving.flips')) b.remove();
    content.classList.add('flipping'); shuffle();
    // The covers themselves are turned, not copies of them, and they keep a parent like the one they had, so that they look the same as before.
    const old = had.filter(([p]) => !p.isConnected).map(([p, r]) => { const g = over(h('div', { class: 'pickable' }, p), r); g.classList.add('flips'); return [g, r]; });
    const began = performance.now(), late = r => Math.min(r.left * .22 + r.top * .22, 560);
    const go = () => {
      if (mine !== turn) return;
      const next = sight(), waits = content.querySelector('.pickable.ghost') || next.some(([p]) => p.firstElementChild?.complete === false);
      if (waits && performance.now() - began < 700 && content.isConnected) return setTimeout(go, 40);
      for (const [g, r] of old) done(g.animate([{ transform: 'perspective(800px) rotateY(0deg)', filter: 'brightness(1)' }, { transform: 'perspective(800px) rotateY(90deg)', filter: 'brightness(.55)' }], { duration: 230, delay: late(r), easing: 'cubic-bezier(.5, 0, .9, .6)', fill: 'both' })).then(() => g.remove());
      for (const [p, r] of next) p.animate([{ transform: 'perspective(800px) rotateY(-90deg)', filter: 'brightness(.55)' }, { transform: 'perspective(800px) rotateY(0deg)', filter: 'brightness(1)' }], { duration: 420, delay: 230 + late(r), easing: SPRING, fill: 'backwards' });
      for (const w of content.querySelectorAll('.explore > .pickable > :not(.pic), .picks > header')) w.animate([{ opacity: 0 }, {}], { duration: 300, delay: 260, fill: 'backwards' });
      content.classList.remove('flipping'); content.classList.add('flipped'); setTimeout(() => { if (mine === turn) content.classList.remove('flipped'); }, 1700);
    };
    requestAnimationFrame(go);
  }
  // Another page was opened meanwhile.
  function stop() { turn++; content.classList.remove('flipping', 'flipped'); for (const b of document.querySelectorAll('.moving.flips')) b.remove(); }
  return { glide, finishing, flip, stop };
}
