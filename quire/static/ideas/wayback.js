import { api, dialog, fail, field, h, toast } from '../ui.js';
import { app, idea } from '../ideas.js';

idea('wayback', {
  detailActions: b => b.kindle && b.status !== 'read' && h('button', { onclick: async e => {
    const button = e.currentTarget;
    button.disabled = true;
    try {
      const r = await api(`/api/ideas/wayback/${b.id}`, { method: 'POST', json: {} });
      if (r.job) app.track(r.job); else toast('Your way back in is ready. It goes to your Kindle the next time you plug it in.');
    } catch (x) { fail(x); } finally { button.disabled = false; }
  } }, 'Send a way back in'),
  setup: async () => {
    try {
      const now = await api('/api/ideas/wayback/setup'), auto = h('input', { type: 'checkbox', checked: now.auto, onchange: () => { more.hidden = !auto.checked; } });
      const days = h('input', { type: 'number', min: 1, max: 365, required: true, value: now.days }), more = h('div', { hidden: !now.auto }, field('Days away before a reminder is made', days, 'Quire checks each time you plug in your Kindle, and makes up to three at a time.'));
      dialog('The way back in', [h('p', { class: 'hint' }, 'Any book you began on your Kindle has a button for a reminder in its details.'), h('label', { class: 'check' }, auto, 'Also put reminders on my Kindle by themselves'), more],
        { onsave: () => api('/api/ideas/wayback/setup', { method: 'PUT', json: { days: Number(days.value), auto: auto.checked } }).then(() => true) });
    } catch (x) { fail(x); }
  },
});
