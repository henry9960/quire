// The switches in Design options, and what each one adds to the page. This file imports nothing, so anything may use it.
const parts = new Map(), chosen = new Map();
export const options = { switches: [], groups: [], modules: [] };

// What app.js offers to the ideas: S, reload, go, openDetail, job and so on. Filled in when it starts.
export const app = {};

// An idea's part of the page. Every hook is optional and is only called while its switch is on:
//   card(b)            something laid over a book's cover (an element, a list or nothing)
//   cover(b, large)    draws the cover of a book that has none; the first idea to return something wins
//   detail(b)          elements for the details panel, under the reading status
//   detailActions(b)   buttons for the details panel, under the main ones
//   nav()              [{ label, icon, n, view }] for the sidebar. They go under Tools, or with Reading and Highlights if `lists`
//   views              { name: { title, draw(content) } }, opened with app.go(name)
//   banner()           something above the covers in All books
//   library(books)     an element in place of the usual covers, or nothing. Cards come from app.card(b)
//   bulk(ids)          buttons for several selected books
//   quote(c)           something under a highlight
//   highlights(b, all) buttons at the top of one book's highlights
//   find(text)         something under the results in Find free books. findIntro() goes above the search box
//   device(d)          something at the top of a connected device's page
//   synced(result)     after a sync
//   saved(id, before)  after the person edited a book's details; `before` is the book as it was
//   turned(on)         the switch was changed, or Quire has just opened. Called whether it is on or off
//   setup()            opens the idea's own settings, from a button in Design options
export function idea(key, hooks) { parts.set(key, hooks); }

export const on = key => chosen.get(key) === true;
export function learn(found) { Object.assign(options, found); chosen.clear(); for (const s of found.switches) chosen.set(s.key, s.on); tell(); }
// Styles follow :root[data-on~="key"], and an idea with turned(on) hears about its switch, also when Quire opens.
export function tell() {
  document.documentElement.dataset.on = [...chosen].filter(([, is]) => is).map(([key]) => key).join(' ');
  for (const [key, p] of parts) p.turned?.(on(key));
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
