import { h } from '../ui.js';
import { idea } from '../ideas.js';

// Paper, title and lines. Quiet enough to stand beside real covers.
const INKS = [['#20303f', '#e4ecf3', '#5f86a8'], ['#26352c', '#e3efe6', '#6a9a7b'], ['#3b2f22', '#f3e8d8', '#b08a55'], ['#3c2626', '#f5e4e0', '#b5766b'], ['#302b3d', '#eae5f3', '#8a7bb0'], ['#353535', '#ececec', '#8b8b8b'], ['#ddd6c6', '#2a2620', '#a08f6d'], ['#cfd8da', '#1f2a2e', '#6d8c95']];
const hash = text => [...text].reduce((n, c) => (n * 31 + c.codePointAt(0)) >>> 0, 7);
const drawn = new Map(); // the Highlights page has books without their lines, so they're remembered from the library

function lines(widths, right) {
  const ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg'), room = Math.max(12, widths.length);
  svg.setAttribute('viewBox', `0 0 100 ${room}`);
  svg.setAttribute('preserveAspectRatio', 'none');
  svg.setAttribute('aria-hidden', 'true');
  widths.forEach((w, i) => {
    const line = document.createElementNS(ns, 'rect');
    for (const [k, v] of Object.entries({ x: right ? 100 - w : 0, y: room - widths.length + i + .25, width: w, height: .5 })) line.setAttribute(k, v);
    svg.append(line);
  });
  return svg;
}

idea('jackets', {
  cover(b) {
    if (b.x?.jackets) drawn.set(b.id, b.x.jackets);
    const by = b.authors[0] || '', n = hash(b.title + by), [paper, ink, line] = INKS[n % INKS.length];
    const small = b.title.length > 45 || b.title.split(/[\s-]+/).some(w => w.length > 9); // long words would be cut in two
    return h('div', { class: `cloth jackets${small ? ' jackets-small' : ''}`, style: { background: paper, borderColor: line, color: ink, '--line': line } },
      h('span', { dir: 'auto' }, b.title), lines(drawn.get(b.id) || [], n % 3 === 0), h('i', { dir: 'auto' }, by));
  },
});
