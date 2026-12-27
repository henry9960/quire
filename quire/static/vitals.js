// What readers and catalogues say about a book, in a row of small figures. One alone would look lost, so it takes two.
import { h, icon } from './ui.js';

const count = n => n.toLocaleString();
const long = minutes => minutes < 55 ? [String(Math.max(5, Math.round(minutes / 5) * 5)), 'minutes'] : [String(Math.round(minutes / 60)), Math.round(minutes / 60) === 1 ? 'hour' : 'hours'];
export function vitals({ rating, rated, pages, rough, minutes, year }) {
  const cell = (big, small, title) => h('div', title ? { title } : {}, h('b', {}, big), h('small', {}, small));
  const [time, unit] = minutes ? long(minutes) : [];
  const cells = [rating && cell([icon('star'), rating.toFixed(1)], `${count(rated)} ${rated === 1 ? 'reader' : 'readers'}`, `${rating} out of 5, from readers on Open Library`),
    time && cell(time, unit, 'About how long it takes at your reading speed'), pages && cell(`${rough ? '~' : ''}${count(pages)}`, 'pages', rough && 'About this many, worked out from its words, because Open Library doesn\u2019t say'), year && cell(String(year), 'published')].filter(Boolean);
  return cells.length > 1 && h('div', { class: 'vitals' }, cells);
}
