import { h } from './ui.js';

export function searchRating(value) {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0 || value > 5) return null;
  const label = `Z-Library rating: ${value.toFixed(1)} out of 5 stars`;
  return h('span', { class: 'search-rating', role: 'img', 'aria-label': label, title: label },
    h('span', { class: 'search-rating-stars', 'aria-hidden': 'true' }, '★★★★★',
      h('span', { class: 'search-rating-fill', style: { width: `${value * 20}%` } }, '★★★★★')),
    h('span', { class: 'search-rating-score', 'aria-hidden': 'true' }, `${value.toFixed(1)}/5`));
}
