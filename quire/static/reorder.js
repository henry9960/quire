// Putting things in another order by dragging them. What is held follows the hand exactly, the others glide out of its way on springs,
// and the page itself is only rearranged once everything has come to rest, so that nothing jumps.
const still = matchMedia('(prefers-reduced-motion: reduce)');
const EDGE = 70;  // how near the edge the page starts to scroll by itself

// What a spring does in a moment. s: { at, speed }.
function pull(s, to, dt, tight = 320, drag = 32) {
  for (let left = dt; left > 0; left -= 1 / 240) { const d = Math.min(left, 1 / 240); s.speed += ((to - s.at) * tight - s.speed * drag) * d; s.at += s.speed * d; }
  return Math.abs(to - s.at) > .15 || Math.abs(s.speed) > 4;
}

// pick: which children of the row can be dragged. moved(items, item): the new order. scroller: what scrolls when the end comes near.
export function reorder(row, { pick, moved, scroller = row }) {
  const items = () => [...row.children].filter(x => x.matches(pick));
  const settle = (all, item) => { const end = [...row.children].filter(x => !x.matches(pick))[0] || null; for (const x of all) row.insertBefore(x, end); if (item) moved(all, item); };
  let busy = null;

  function start(item, e, first) {
    busy?.();
    const all = items(), box = row.getBoundingClientRect(), n = all.length;
    // Where every place is, inside the row. These don't change while something is held.
    const spots = all.map(x => { const r = x.getBoundingClientRect(); return { x: r.left - box.left + row.scrollLeft, y: r.top - box.top + row.scrollTop, w: r.width, h: r.height }; });
    const me = all.indexOf(item), home = item.getBoundingClientRect(), grab = { x: first.clientX - home.left, y: first.clientY - home.top }, hand = { x: e.clientX, y: e.clientY };
    const moves = all.map(() => ({ x: { at: 0, speed: 0 }, y: { at: 0, speed: 0 } })), held = { x: { at: home.left, speed: 0 }, y: { at: home.top, speed: 0 }, size: { at: 1, speed: 0 }, lean: { at: 0, speed: 0 } };
    const ghost = item.cloneNode(true), away = new AbortController();
    let order = all.map((_, i) => i), at = me, down = true, frame = 0, last = performance.now(), before = hand.x, quick = 0;
    ghost.classList.add('in-hand'); ghost.removeAttribute('id'); ghost.setAttribute('aria-hidden', 'true'); ghost.inert = true;
    Object.assign(ghost.style, { width: `${home.width}px`, height: `${home.height}px`, transformOrigin: `${grab.x}px ${grab.y}px`, transform: `translate3d(${home.left}px, ${home.top}px, 0)` });
    document.body.append(ghost); row.classList.add('reordering'); item.classList.add('lifted'); document.documentElement.classList.add('dragging');

    const place = to => { if (to === at) return; order = all.map((_, i) => i).filter(i => i !== me); order.splice(to, 0, me); at = to; };
    // The place whose middle is nearest. The one it has now is given up a little later than another is taken, so that it never flickers between two.
    function nearest() {
      const b = row.getBoundingClientRect(), x = hand.x - grab.x + home.width / 2 - b.left + row.scrollLeft, y = hand.y - grab.y + home.height / 2 - b.top + row.scrollTop;
      const far = s => Math.hypot(x - s.x - s.w / 2, y - s.y - s.h / 2);
      let best = at; for (let i = 0; i < n; i++) if (far(spots[i]) < far(spots[best]) - (best === at ? 14 : 0)) best = i;
      return best;
    }
    const look = () => place(nearest());
    function creep(dt) {
      const b = scroller.getBoundingClientRect(), by = hand.y < b.top + EDGE ? -Math.min(1, (b.top + EDGE - hand.y) / EDGE) : hand.y > b.bottom - EDGE ? Math.min(1, (hand.y - b.bottom + EDGE) / EDGE) : 0;
      if (by) { scroller.scrollTop += by * Math.abs(by) * 1100 * dt; look(); }
    }
    function step(now) {
      if (!row.isConnected) return finish(false);  // the page was drawn again meanwhile
      const dt = Math.min(.04, (now - last) / 1000); last = now;
      if (down) creep(dt);
      let going = down;
      order.forEach((i, spot) => {
        if (i === me) return;
        const m = moves[i], a = pull(m.x, spots[spot].x - spots[i].x, dt), b = pull(m.y, spots[spot].y - spots[i].y, dt);
        all[i].style.transform = a || b || m.x.at || m.y.at ? `translate3d(${m.x.at}px, ${m.y.at}px, 0)` : ''; if (a || b) going = true;
      });
      if (down) {
        const x = hand.x - grab.x, y = hand.y - grab.y;
        if (dt) { held.x.speed = held.x.speed * .6 + (x - held.x.at) / dt * .4; held.y.speed = held.y.speed * .6 + (y - held.y.at) / dt * .4; }
        held.x.at = x; held.y.at = y; quick += ((hand.x - before) / Math.max(dt, .008) - quick) * .18; before = hand.x;
      } else {
        const b = row.getBoundingClientRect(), s = spots[at], c = pull(held.x, b.left - row.scrollLeft + s.x, dt, 360, 34), d = pull(held.y, b.top - row.scrollTop + s.y, dt, 360, 34); quick = 0; if (c || d) going = true;
      }
      pull(held.size, down ? 1.03 : 1, dt, 380, 34); pull(held.lean, Math.max(-3.5, Math.min(3.5, quick / 420)), dt, 260, 26);
      ghost.style.transform = `translate3d(${held.x.at}px, ${held.y.at}px, 0) rotate(${held.lean.at}deg) scale(${held.size.at})`;
      if (going) frame = requestAnimationFrame(step); else finish(true);
    }
    function finish(whole) {
      cancelAnimationFrame(frame); away.abort(); busy = null;
      if (whole && at !== me && row.isConnected) settle(order.map(i => all[i]));
      for (const x of all) x.style.transform = '';
      item.classList.remove('lifted'); row.classList.remove('reordering'); document.documentElement.classList.remove('dragging'); ghost.remove();
    }
    function let_go(keep) {
      if (!down) return;
      down = false; document.documentElement.classList.remove('dragging'); ghost.classList.add('landing');
      const stop = c => { c.preventDefault(); c.stopPropagation(); };  // letting go isn't a click
      addEventListener('click', stop, { capture: true, once: true }); setTimeout(() => removeEventListener('click', stop, { capture: true }));
      if (!keep) place(me);
      if (at !== me) moved(order.map(i => all[i]), item);
      if (still.matches) finish(true);
    }
    busy = () => finish(true);
    addEventListener('pointermove', m => { if (!down) return; hand.x = m.clientX; hand.y = m.clientY; look(); }, { signal: away.signal });
    addEventListener('pointerup', () => let_go(true), { signal: away.signal }); addEventListener('pointercancel', () => let_go(false), { signal: away.signal }); addEventListener('blur', () => let_go(false), { signal: away.signal });
    addEventListener('keydown', k => { if (k.key === 'Escape') { k.preventDefault(); k.stopPropagation(); let_go(false); } }, { signal: away.signal, capture: true });
    look(); frame = requestAnimationFrame(step);
  }

  row.addEventListener('dragstart', e => { if (e.target.closest?.(pick)) e.preventDefault(); });
  row.addEventListener('pointerdown', e => {
    const item = [...row.children].find(x => x.matches(pick) && x.contains(e.target));
    if (!item || e.button || e.ctrlKey || e.metaKey || e.shiftKey || e.target.closest('button.icon')) return;
    e.stopPropagation();  // the row doesn't scroll along
    const over = new AbortController(), signal = over.signal, touch = e.pointerType === 'touch', go = m => { over.abort(); clearTimeout(wait); start(item, m, e); };
    // A finger that moves at once is scrolling. One that rests on something picks it up.
    const wait = touch ? setTimeout(() => { const no = t => t.preventDefault(); addEventListener('touchmove', no, { passive: false }); addEventListener('pointerup', () => removeEventListener('touchmove', no), { once: true }); go(e); }, 320) : 0;
    addEventListener('pointermove', m => { if (Math.hypot(m.clientX - e.clientX, m.clientY - e.clientY) < 5) return; if (touch) { clearTimeout(wait); over.abort(); } else go(m); }, { signal });
    for (const type of ['pointerup', 'pointercancel']) addEventListener(type, () => { clearTimeout(wait); over.abort(); }, { signal });
  });
  // With the keyboard: Alt and an arrow.
  row.addEventListener('keydown', e => {
    const by = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[e.key], item = e.altKey && by && [...row.children].find(x => x.matches(pick) && x.contains(document.activeElement));
    if (!item) return;
    e.preventDefault(); e.stopPropagation(); busy?.();
    const all = items(), i = all.indexOf(item), to = i + by, had = document.activeElement;
    if (to < 0 || to >= all.length) return;
    all.splice(i, 1); all.splice(to, 0, item); settle(all, item); had.focus();
  });
  return row;
}
