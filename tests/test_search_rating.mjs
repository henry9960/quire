import test from 'node:test';
import assert from 'node:assert/strict';
import { searchRating } from '../quire/static/search-rating.js';

// Exercise the real DOM renderer without starting a browser or contacting a provider.
globalThis.document = { createElement(tag) { return {
  tag, attrs: {}, children: [], style: {},
  setAttribute(k, v) { this.attrs[k] = v; },
  append(...kids) { this.children.push(...kids); }
}; } };

test('fractional stars preserve the supplied score and have an accessible label', () => {
  const el = searchRating(4.25);
  assert.equal(el.attrs.role, 'img');
  assert.equal(el.attrs['aria-label'], 'Z-Library rating: 4.3 out of 5 stars');
  assert.equal(el.children[0].children[1].style.width, '85%');
  assert.equal(el.children[1].children[0], '4.3/5');
});

test('unknown and invalid ratings render nothing; valid endpoints are kept', () => {
  for (const value of [null, undefined, '', '4', NaN, Infinity, -1, 6]) assert.equal(searchRating(value), null);
  assert.equal(searchRating(0).children[0].children[1].style.width, '0%');
  assert.equal(searchRating(5).children[0].children[1].style.width, '100%');
});
