import { api, dialog, fail, h, plural, toast } from '../ui.js';
import { app, idea } from '../ideas.js';

async function preview(b) {
  let found;
  try { found = await api(`/api/ideas/scenes/${b.id}`); } catch (e) { return fail(e); }
  if (!found.scenes.length) return toast('There\u2019s nothing here to make a book of yet. Highlight something on your Kindle, then plug it in.');
  const total = h('p', { class: 'hint', role: 'status' }), boxes = new Map();
  const ids = () => [...boxes].filter(([, box]) => box.checked).map(([id]) => id);
  const count = () => {
    const on = found.scenes.filter(s => boxes.get(s.id).checked), words = on.reduce((n, s) => n + s.words, 0), share = found.whole && 100 * words / found.whole;
    total.textContent = `${plural(on.length, 'scene')}, about ${plural(words, 'word')}${share >= 1 ? `. That\u2019s ${Math.round(share)}% of the book\u2019s length` : ''}.`;
  };
  let chapter = null;
  const list = found.scenes.flatMap((s, i) => {
    const box = h('input', { type: 'checkbox', checked: true, onchange: count }), name = s.placed ? s.chapter : 'Without a place';
    boxes.set(s.id, box);
    const head = name !== chapter && name ? h('h3', {}, name) : null;
    chapter = name;
    return [head, h('label', { class: 'scenes-one' }, box, h('span', { class: 'scenes-text' }, h('span', { class: 'scenes-hidden' }, `Scene ${i + 1}`), s.paras.map(p => [p.runs.length > 0 && h('span', {}, p.runs.map(([t, on]) => on ? h('b', {}, t) : t)),
      p.notes.map(n => h('span', { class: 'scenes-note' }, 'You wrote: ', n))])))];
  });
  count();
  const el = dialog(found.title, [h('p', { class: 'hint' }, 'What you highlighted is in bold, with the rest of its paragraph around it. Untick what you want to leave out.'), total, h('div', { class: 'scenes-list' }, list)], {
    wide: true, save: 'Send to Kindle',
    left: h('button', { type: 'button', onclick: async e => {
      const button = e.currentTarget;
      button.disabled = true;
      try {
        const made = await api(`/api/ideas/scenes/${b.id}/epub`, { method: 'POST', json: { ids: ids() } });
        el.close(); toast(`${made.title} is in your library`, { action: 'Show it', run: () => app.openDetail(made.book).catch(fail) }); app.reload({ keep: true }).catch(fail);
      } catch (x) { button.disabled = false; el.querySelector('.error').textContent = x.message; }
    } }, 'Add to library'),
    onsave: async () => {
      const sent = await api(`/api/ideas/scenes/${b.id}/send`, { method: 'POST', json: { ids: ids() } });
      if (sent.job) app.track(sent.job); else toast('Your scenes go to your Kindle the next time you plug it in.');
    },
  });
}

idea('scenes', { highlights: b => h('button', { onclick: () => preview(b) }, 'Make a scenes book') });
