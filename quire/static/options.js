// The Design options panel: a switch for each idea. It stays open while the person looks around.
import { api, fail, h, icon } from './ui.js';
import { app, learn, options, partOf } from './ideas.js';

let panel = null;
export const optionsOpen = () => !!panel;
export function closeOptions() { panel?.remove(); panel = null; const b = document.querySelector('#options'); b.setAttribute('aria-expanded', 'false'); }

export async function toggleOptions() {
  if (panel) return closeOptions();
  try { learn(await api('/api/options')); } catch (e) { return fail(e); }
  if (panel) return;  // pressed twice
  const row = s => {
    const box = h('input', { type: 'checkbox', role: 'switch', checked: s.on, disabled: !s.ready, onchange: async () => {
      try { learn(await api('/api/options', { method: 'PUT', json: { key: s.key, on: box.checked } })); } catch (e) { box.checked = !box.checked; return fail(e); }
      setup.hidden = !box.checked || !partOf(s.key)?.setup;
      app.refresh();
    } });
    const setup = h('button', { type: 'button', class: 'link', hidden: !s.on || !partOf(s.key)?.setup, onclick: () => partOf(s.key).setup() }, 'Set up');
    return h('div', { class: s.ready ? 'opt' : 'opt later' }, h('label', {}, h('span', { class: 'words' }, h('b', {}, s.label), h('span', {}, s.what), s.unproven && h('span', { class: 'untried' }, s.unproven), s.off && h('span', { class: 'off' }, s.off)), box, h('i')), setup);
  };
  panel = h('section', { id: 'optionpanel', 'aria-label': 'Design options' },
    h('header', {}, h('h2', {}, 'Design options'), h('button', { class: 'icon', 'aria-label': 'Close design options', onclick: () => { closeOptions(); document.querySelector('#options').focus(); } }, icon('close'))),
    h('div', { class: 'in' }, options.groups.map(g => { const rows = options.switches.filter(s => s.group === g); return rows.length ? h('fieldset', {}, h('legend', {}, g), rows.map(row)) : null; })));
  document.body.append(panel);
  document.querySelector('#options').setAttribute('aria-expanded', 'true');
  panel.querySelector('input:enabled')?.focus({ preventScroll: true });
}
