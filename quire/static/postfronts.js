// The front of a post: what it looks like before it is opened. Each site has a colour of its own, and all of them are equally calm.
import { h } from './ui.js';

const HUES = [255, 40, 165, 330, 85, 210, 300, 130];
export const hue = site => HUES[site.look % HUES.length];

// As large as a title can be in a space, in hundredths of the cover's width: the largest size at which its lines fit.
const pen = document.createElement('canvas').getContext('2d'), SERIF = '"Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif';
function size(text, wide, high, most, least, line) {
  pen.font = `400 100px ${SERIF}`;
  const long = s => pen.measureText(s).width / 100, space = long(' '), words = text.split(/\s+/).map(long);
  for (let at = most; at > least; at -= .25) {
    let lines = 1, x = 0;
    for (const w of words) { if (x && x + space + w > wide / at) { lines++; x = w; } else x += (x && space) + w; if (w > wide / at) lines += 99; }
    if (lines * line * at <= high) return at;
  }
  return least;
}

// Its picture in a frame with the title under it. Without a picture the title has the whole front.
export function postFront(p, site) {
  const box = (art, ...room) => h('div', { class: `pf${art ? '' : ' plain-front'}`, style: { '--h': hue(site) } }, art ? h('div', { class: 'print' }, art) : h('i', { 'aria-hidden': 'true' }), h('b', { style: { '--size': `${size(p.title, ...room).toFixed(2)}cqi` } }, p.title), h('span', {}, site.name));
  const bare = () => box(null, 97, 92, 17, 9, 1.16);
  if (!p.art) return bare();
  const front = box(h('img', { src: `/covers/post-${p.key}.jpg`, alt: '', loading: 'lazy', draggable: 'false', onerror: () => front.replaceWith(bare()) }), 97, 56, 14, 8.5, 1.2);
  return front;
}
