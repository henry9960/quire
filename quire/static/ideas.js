// What the ideas in quire/ideas add to the page, and what it knows about them. This file imports nothing, so anything may use it.
const parts = new Map(), chosen = new Set();
export const ideas = { built: [], later: [], modules: [] };

// What app.js offers to the ideas: S, reload, go, openDetail, job and so on. Filled in when it starts.
export const app = {};

// An idea's part of the page. Every hook is optional, and none is called for one that isn't ready:
//   card(b)            something laid over a book's cover (an element, a list or nothing)
//   cover(b, large)    draws the cover of a book that has none; the first idea to return something wins
//   detail(b)          elements for the details panel, under the reading status
//   detailActions(b)   buttons for the details panel, under the main ones
//   nav()              [{ label, icon, view }] for the sidebar
//   views              { name: { title, draw(content) } }, opened with app.go(name)
//   bulk(ids)          buttons for several selected books
//   highlights(b, all) buttons at the top of one book's highlights
//   device(d)          something at the top of a connected device's page
//   synced(result)     after a sync
//   saved(id, before)  after the person edited a book's details; `before` is the book as it was
//   setup()            opens the idea's own settings, from Settings
export function idea(key, hooks) { parts.set(key, hooks); }

export const on = key => chosen.has(key);
// Styles follow :root[data-on~="key"].
export function learn(found) {
  Object.assign(ideas, found); chosen.clear();
  for (const b of found.built) chosen.add(b.key);
  document.documentElement.dataset.on = [...chosen].join(' ');
}
export const partOf = key => parts.get(key);
const active = hook => [...parts].filter(([key, p]) => p[hook] && on(key));
// Everything the active ideas have to add in one place. One that breaks never takes the page with it.
export function gather(hook, ...args) {
  return active(hook).flatMap(([key, p]) => { try { return p[hook](...args) ?? []; } catch (e) { console.error(key, hook, e); return []; } }).filter(Boolean);
}
export const first = (hook, ...args) => gather(hook, ...args)[0];
export const view = name => active('views').map(([, p]) => p.views[name]).find(Boolean);

// A new icon for icon(name): the inside of a 24 by 24 drawing.
export function addIcon(name, drawing) {
  const doc = new DOMParser().parseFromString(`<svg xmlns="http://www.w3.org/2000/svg"><symbol id="i-${name}" viewBox="0 0 24 24">${drawing}</symbol></svg>`, 'image/svg+xml');
  document.querySelector('.defs').append(document.importNode(doc.documentElement.firstChild, true));
}
