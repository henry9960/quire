import { api, fail, h, toast } from '../ui.js';
import { app, idea } from '../ideas.js';

const part = n => `${n < 1 ? 'under 1' : Math.floor(n)}%`;
idea('notme', {
  detail: b => {
    const x = b.x?.notme;
    if (!x) return null;
    const use = async () => {
      try { await api(`/api/ideas/notme/use/${b.id}`, { method: 'POST', json: {} }); toast(`Your place is now ${part(x.said)}`); await app.reload({ keep: true }); } catch (e) { fail(e); }
    };
    return h('div', { class: 'notme' }, h('p', {}, `Your Kindle says ${part(x.said)}, but that looked like a jump. Quire kept ${part(x.kept)}.`), h('button', { onclick: use }, `Use ${part(x.said)}`));
  },
});
