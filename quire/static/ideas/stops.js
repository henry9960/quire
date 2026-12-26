import { api, dialog, fail, field, h, toast } from '../ui.js';
import { idea } from '../ideas.js';

idea('stops', {
  setup: async () => {
    let now;
    try { now = await api('/api/ideas/stops'); } catch (e) { return fail(e); }
    const speed = h('input', { type: 'number', min: 80, max: 800, step: 10, value: now.speed, required: true });
    dialog('Good places to stop', [
      field('Words you read in a minute', speed, `Most people read about ${now.usual}. A higher number makes every chapter shorter.`),
      h('p', { class: 'hint' }, `In the Kindle\u2019s contents, \u201cThe Well, 40 min\u201d is the whole chapter. A chapter of over ${now.long} minutes also gets lines such as \u201cStop 1, then 9 min\u201d, where the author left a break. The time is how long it is to the next line.`),
      h('p', { class: 'hint' }, 'It applies to books you send for the first time. Books already on your Kindle stay as they are.'),
    ], { onsave: async () => { await api('/api/ideas/stops', { method: 'PUT', json: { speed: Number(speed.value) } }); toast('Saved'); } });
  },
});
