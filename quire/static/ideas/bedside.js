import { api, coverOf, dialog, fail, h, plural, toast } from '../ui.js';
import { app, idea } from '../ideas.js';

const look = id => api(`/api/ideas/bedside/${id}`);
const named = f => ({ id: f.id, name: f.name });
const place = b => b.place?.percent >= 1 ? `${Math.floor(b.place.percent)}% read` : 'Not started';

function sendHome(d, f) {
  dialog(`Send \u201c${f.book.title}\u201d home?`, [h('p', {}, 'It comes off the Kindle and stays in your library, with your place and highlights. When you bring it back, Quire puts your place back too.'),
    !f.sent && h('p', { class: 'hint' }, 'This copy wasn\u2019t put there by Quire. The one in your library may be a different edition.')],
  { save: 'Send home', onsave: () => app.start(`/api/ideas/bedside/${d.id}/home`, { home: [named(f)] }) });
}

// Bring a book, asking which goes home when the places are taken.
async function bring(b, d) {
  let now;
  try { now = await look(d.id); } catch (e) { return fail(e); }
  if (now.books.some(f => f.book.id === b.id)) return toast(`\u201c${b.title}\u201d is already on ${d.name}`);
  const go = home => app.start(`/api/ideas/bedside/${d.id}/bring`, { book: b.id, home }), must = now.books.length + 1 - now.places;
  if (must <= 0) return go([]).catch(fail);
  const boxes = now.books.map(() => h('input', { type: must === 1 ? 'radio' : 'checkbox', name: 'home' }));
  dialog(must === 1 ? 'Which book goes home?' : `Which ${must} books go home?`, [
    h('p', {}, `${d.name} has ${plural(now.books.length, 'book')}, and there are ${now.places} places. The ones you choose come off the Kindle, with your place kept in Quire.`),
    h('div', { class: 'bedside-pick' }, now.books.map((f, i) => h('label', {}, boxes[i], h('span', { class: 'bedside-cover' }, coverOf(f.book)), h('span', {}, f.book.title, h('small', { class: 'hint' }, place(f.book), !f.sent && '. Not put there by Quire, so your library\u2019s copy may be a different edition')))))],
  { save: must === 1 ? 'Swap them' : 'Send home and bring this one', onsave: async () => {
    const home = now.books.filter((_, i) => boxes[i].checked);
    if (home.length < must) throw new Error(must === 1 ? 'Choose the book that goes home.' : `Choose ${must} books.`);
    await go(home.map(named));
  } });
}

idea('bedside', {
  detailActions: b => app.S.devices.filter(d => d.profile === 'kindle' && !d.problem).slice(0, 1).map(d => h('button', { onclick: () => bring(b, d) }, 'Put by your bed')),
  device(d) {
    if (d.profile !== 'kindle') return null;
    const box = h('section', { class: 'bedside', 'aria-label': 'By your bed' });
    look(d.id).then(({ books, places, others }) => {
      const free = Math.max(0, places - books.length);
      box.replaceChildren(h('h3', {}, 'By your bed'),
        books.length > places ? h('p', { class: 'bedside-over' }, `There are ${books.length} books here and ${places} places. Choose ${books.length - places === 1 ? 'one' : books.length - places} to send home.`)
          : h('p', { class: 'hint' }, free ? `Room for ${plural(free, 'more book')}. Open a book in your library and choose Put by your bed.` : 'All three places are taken. Bring another book and Quire asks which one goes home.'),
        h('ul', {}, books.map(f => h('li', {}, h('div', { class: 'bedside-cover' }, coverOf(f.book)), h('b', { title: f.book.title }, f.book.title), h('span', { class: 'hint' }, place(f.book)),
          h('button', { 'aria-label': `Send ${f.book.title} home`, onclick: () => sendHome(d, f) }, 'Send home'))),
        Array.from({ length: free }, () => h('li', { class: 'bedside-free' }, h('div', { class: 'bedside-cover' }, 'Free')))),
        others > 0 ? h('p', { class: 'hint' }, `${plural(others, 'other book')} on this Kindle ${others === 1 ? 'isn\u2019t' : 'aren\u2019t'} in your library, so ${others === 1 ? 'it isn\u2019t' : 'they aren\u2019t'} counted.`) : '');
    }).catch(e => box.replaceChildren(h('p', { class: 'hint' }, e.message)));
    return box;
  },
});
