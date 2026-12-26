import { api, fail, h, plural, toast } from '../ui.js';
import { addIcon, app, idea } from '../ideas.js';

addIcon('typo', '<path d="M4 20h4L19 9l-4-4L4 16zM13 7l4 4"/>');
let waiting = 0, asked = false;
const count = () => api('/api/ideas/typo/count').then(({ n }) => { if (n !== waiting) { waiting = n; app.drawSections?.(); } }).catch(() => {});
const day = t => new Date(t).toLocaleDateString(undefined, { day: 'numeric', month: 'long' });

function place(p, word) {
  const box = h('input', { type: 'checkbox', checked: p.tick, 'aria-label': p.later ? `Correct the one ${Math.floor(p.percent)}% of the way in, further than you\u2019ve read` : `Correct: ${p.before}${p.words}${p.after}` }), now = h('ins', {}, word.value);
  word.addEventListener('input', () => { now.textContent = word.value; });
  const line = h('span', {}, p.before, h('del', {}, p.words), ' ', now, p.after);
  const text = h('span', { class: 'typo-text' });
  // A sentence from further on could give something away, so it waits for a click.
  if (p.later) text.append(`At ${Math.floor(p.percent)}%, further than you\u2019ve read. `, h('button', { type: 'button', class: 'link', onclick: e => { e.preventDefault(); text.replaceChildren(line); } }, 'Show the sentence'));
  else text.append(line);
  return { el: h('div', { class: 'typo-place' }, box, text), box, id: p.id };
}

function bookOf(found, draw) {
  const parts = found.fixes.map(f => {
    const word = h('input', { value: f.new, 'aria-label': `What \u201c${f.old}\u201d should be`, disabled: !f.places.length }), places = f.places.map(p => place(p, word));
    const marked = places.slice(0, 1), others = places.slice(1), n = others.length + (f.more || 0);
    const skip = async () => {
      try {
        await api(`/api/ideas/typo/skip/${f.mark}`, { method: 'POST', json: {} });
        toast('Left as it is.', { action: 'Undo', run: () => api(`/api/ideas/typo/skip/${f.mark}`, { method: 'POST', json: { undo: true } }).then(draw).catch(fail) });
        draw();
      } catch (e) { fail(e); }
    };
    const el = h('section', { class: 'typo-fix' },
      h('div', { class: 'typo-words' }, h('span', {}, h('small', { class: 'hint' }, 'In the book'), h('b', {}, f.old || f.marked)), h('label', {}, h('small', { class: 'hint' }, 'Should be'), word), h('button', { type: 'button', onclick: skip }, 'Leave it')),
      f.why && h('p', { class: 'hint' }, f.why), marked.map(p => p.el),
      marked.length > 0 && f.sure === false && h('p', { class: 'hint' }, 'These words are close together in several places, so check that this is the one you marked. If it isn\u2019t, untick it and tick the right one below.'),
      n > 0 && h('details', { open: others.length < 6 }, h('summary', {}, `The same ${f.old.includes(' ') ? 'words' : 'word'} ${n === 1 ? 'once more' : `${n.toLocaleString()} more times`}`),
        f.common && h('p', { class: 'hint' }, 'These are often right elsewhere, so none is ticked.'), others.map(p => p.el), f.more > 0 && h('p', { class: 'hint' }, `And ${f.more.toLocaleString()} more that aren\u2019t shown.`)));
    return { el, f, word, places };
  });
  const save = async () => {
    const fixes = parts.map(p => ({ mark: p.f.mark, old: p.f.old, new: p.word.value, places: p.places.filter(x => x.box.checked).map(x => x.id) })).filter(f => f.places.length);
    button.disabled = true;
    try {
      const r = await api(`/api/ideas/typo/${found.book}/fix`, { method: 'POST', json: { stamp: found.stamp, fixes } });
      toast(`${plural(r.count, 'place')} corrected in ${found.title}.`, { action: 'Undo', run: () => undo(found.book, r.batch, draw) });
      app.reload({ keep: true }).catch(fail);
      draw();
    } catch (e) { fail(e); button.disabled = false; }
  };
  const button = h('button', { class: 'primary', onclick: save }, 'Correct the book');
  return h('section', { class: 'typo-book' }, h('h3', {}, found.title), found.problem ? h('p', { class: 'hint' }, found.problem) : found.about && h('p', { class: 'hint' }, found.about), parts.map(p => p.el),
    parts.some(p => p.places.length) && [h('p', { class: 'hint' }, found.kindle ? found.again : 'If this book is on a Kindle, the old copy stays there until you send the book again.'), h('div', { class: 'row-of' }, button, h('span', { class: 'hint' }, 'The file as it is now goes to Quire\u2019s trash.'))]);
}

async function undo(book, batch, draw) {
  try {
    await api(`/api/ideas/typo/${book}/undo/${batch}`, { method: 'POST', json: {} });
    toast('The book is as it was.');
    app.reload({ keep: true }).catch(fail);
    if (app.S.view === 'typo') draw();
  } catch (e) { fail(e); }
}

async function draw(content) {
  const again = () => app.S.view === 'typo' && draw(content).catch(fail), top = content.scrollTop;
  const { books, done } = await api('/api/ideas/typo');
  const found = (await Promise.all(books.map(b => api(`/api/ideas/typo/${b.id}`).catch(e => { fail(e); return null; })))).filter(Boolean);
  if (app.S.view !== 'typo') return;
  count();
  if (!found.length && !done.length) {
    return void content.replaceChildren(h('div', { class: 'empty' }, h('h2', {}, 'No typos to fix'),
      h('p', {}, 'When you see a mistake on your Kindle, highlight only the wrong words and add a note such as \u201cfix their\u201d. The next time you plug the Kindle in, the sentence is here to correct.')));
  }
  content.replaceChildren(h('div', { class: 'page typo' }, h('header', {}, h('div', {}, h('h2', {}, 'Typos'), h('p', { class: 'hint' }, 'From your highlights with a \u201cfix\u201d note. Only the places you tick are changed.'))),
    found.length ? found.map(f => bookOf(f, again)) : h('p', {}, 'Nothing is waiting.'),
    done.length > 0 && [h('h3', {}, 'Corrected'), done.map(d => h('div', { class: 'found' }, h('div', {}, h('b', {}, d.title), h('p', {}, d.fixes.map(f => `\u201c${f.old}\u201d is now \u201c${f.new}\u201d`).join('. ')), h('small', { class: 'hint' }, `${plural(d.count, 'place')}, ${day(d.made)}`)),
      d.undo && h('button', { onclick: () => undo(d.book, d.id, again) }, 'Undo')))]));
  content.scrollTop = top;
}

idea('typo', {
  nav: () => { if (!asked) { asked = true; count(); } return [{ label: 'Typos', icon: 'typo', n: waiting || undefined, view: 'typo' }]; },
  views: { typo: { title: 'Typos', draw } },
  synced: () => count(),
});
