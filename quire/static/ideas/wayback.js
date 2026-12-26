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
      const days = h('input', { type: 'number', min: 1, max: 365, required: true, value: (await api('/api/ideas/wayback/setup')).days });
      dialog('The way back in', field('Days away before a reminder is made', days, 'Quire checks each time you plug in your Kindle. Any book\u2019s details have a button to make one sooner.'),
        { onsave: () => api('/api/ideas/wayback/setup', { method: 'PUT', json: { days: Number(days.value) } }).then(() => true) });
    } catch (x) { fail(x); }
  },
});
