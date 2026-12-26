import { api, dialog, fail, field, h, toast } from '../ui.js';
import { app, idea } from '../ideas.js';

// Roughly what the choices look like. The Kindle has the last word.
const LOOK = {
  lines: v => ({ lineHeight: v }), margins: v => ({ paddingLeft: `${v}%`, paddingRight: `${v}%` }), align: v => ({ textAlign: v }), size: v => ({ fontSize: `${v * 15}px` }),
};
async function setup() {
  let now;
  try { now = await api('/api/ideas/fitting'); } catch (e) { return fail(e); }
  const sample = h('div', { class: 'fitting-sample', 'aria-label': 'Sample' },
    h('p', {}, 'The room above the bakery was still to let. It had one window, a table and a bed that sloped towards the wall.'),
    h('p', {}, '\u201cYou\u2019ll wake at four,\u201d said the baker. \u201cEverybody does. It\u2019s the ovens, and the gulls, and then it\u2019s the ovens again.\u201d'),
    h('p', {}, 'Marta said that she woke at four anyway, and put her case down on the bed.'));
  const picks = new Map(now.choices.map(c => [c.key, h('select', { onchange: () => show() }, h('option', { value: '' }, 'As each book has it'), c.options.map(o => h('option', { value: o.value, selected: now.profile[c.key] === o.value }, o.label)))]));
  const show = () => {
    sample.removeAttribute('style');
    for (const [k, look] of Object.entries(LOOK)) if (picks.get(k).value) Object.assign(sample.style, look(picks.get(k).value));
    sample.dataset.paragraphs = picks.get('paragraphs').value;
  };
  show();
  const send = async () => {
    try {
      const sent = await api('/api/ideas/fitting/book', { method: 'POST', json: {} });
      el.close();
      if (sent.job) app.track(sent.job); else toast('The fitting goes to your Kindle the next time you plug it in.');
    } catch (e) { fail(e); }
  };
  const where = { waiting: 'The fitting is ready. It goes to your Kindle when you plug it in.', sent: `The fitting is on your Kindle. ${now.answered ? `${now.answered} of 6 pairs answered so far.` : 'Highlight your choices, then plug it in.'}` }[now.state];
  const el = dialog('The fitting', [
    h('div', { class: 'way' }, h('div', {}, h('b', {}, now.done ? 'Do the eye test again' : 'Take the eye test'), h('p', { class: 'hint' }, where || 'A small Kindle book with six pairs of paragraphs. Highlight the one in each pair that\u2019s easier to read, and Quire fills in the choices below.')),
      h('button', { type: 'button', class: now.done ? '' : 'primary', onclick: send }, now.done ? 'Try again' : 'Send to Kindle')),
    h('h3', {}, 'How your books are set'),
    h('div', { class: 'fitting-picks' }, now.choices.map(c => field(c.label, picks.get(c.key)))),
    sample,
    h('p', { class: 'hint' }, 'This applies to books you send for the first time. Headings, poems, tables and pictures keep their own look, and books already on your Kindle stay as they are.'),
  ], { onsave: async () => { await api('/api/ideas/fitting', { method: 'PUT', json: Object.fromEntries([...picks].map(([k, s]) => [k, s.value])) }); toast('Saved'); } });
}

idea('fitting', { setup });
