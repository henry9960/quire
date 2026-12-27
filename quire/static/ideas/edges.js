import { h, plural } from '../ui.js';
import { idea } from '../ideas.js';

const round = n => n >= 10000 ? Math.round(n / 1000) * 1000 : n >= 1000 ? Math.round(n / 100) * 100 : n;
// speed is how many words the person reads in a minute, from Settings. To the nearest ten minutes, or the hour in a long book.
export function lengthOf(words, speed) {
  const minutes = words / speed, tens = Math.round(minutes / 10) * 10, hours = Math.floor(tens / 60), rest = tens % 60;
  const time = minutes < 1 ? 'Under a minute' : tens < 60 ? `About ${plural(Math.round(minutes), 'minute')}` : minutes >= 600 || !rest ? `About ${plural(Math.round(minutes / 60), 'hour')}` : `About ${hours} hr ${rest} min`;
  return `${time}, ${plural(round(words), 'word')}`;
}
// 6 pixels for a short story up to 16 for the longest books, from about 180,000 words.
const thickness = words => Math.min(16, Math.round(6 + words / 18000));
const says = b => [lengthOf(b.x.edges.words, b.x.edges.speed), b.place?.percent >= 1 && `You are ${Math.floor(b.place.percent)}% through`, b.x.edges.marks.length && 'Flags show your highlights'].filter(Boolean).join('. ');

idea('edges', {
  card: b => b.x?.edges && h('span', { class: 'edges', title: says(b), style: { '--thick': `${thickness(b.x.edges.words)}px` } },
    b.place?.percent > 0 && h('i', { class: 'edges-ribbon', style: { height: `${Math.min(100, b.place.percent)}%` } }),
    b.x.edges.marks.map(p => h('i', { class: 'edges-flag', style: { top: `calc((100% - 3px) * ${p / 100})` } }))),
});
