// Sorting books into themes: a look at what each would get, before anything is changed.
import { api, dialog, h, plural } from './ui.js';

export async function sortThemes(reload) {
  const said = h('p', { class: 'hint', 'aria-live': 'polite' }, 'Looking through your books\u2026'), list = h('div', { class: 'sorting' }), later = h('input', { type: 'checkbox', checked: true }), found = [];
  let open = true;
  const el = dialog('Sort into themes', [said, list], { save: 'Use these themes', wide: true, left: h('label', { class: 'check' }, later, 'Do the same to books I add later'), onsave: async () => {
    await api('/api/themes', { method: 'POST', json: { books: found.filter(b => b.keep.size).map(b => ({ id: b.id, themes: [...b.keep] })), later: later.checked } });
    await reload({ keep: true });
  } });
  const save = el.querySelector('footer .primary');
  el.addEventListener('close', () => { open = false; });
  save.disabled = true;
  try {
    const { ids } = await api('/api/ids');
    for (let i = 0; i < ids.length && open; i += 8) {
      const { books } = await api('/api/themes/suggest', { method: 'POST', json: { ids: ids.slice(i, i + 8) } });
      for (const b of books) {
        b.keep = new Set(b.themes); found.push(b);
        list.append(h('div', {}, h('div', {}, h('b', {}, b.title), h('small', {}, b.tags.length ? `Now: ${b.tags.join(', ')}` : 'No tags now')),
          h('div', { class: 'tags' }, b.themes.length ? b.themes.map(t => h('button', { type: 'button', 'aria-pressed': 'true', onclick: e => { const on = !b.keep.has(t); b.keep[on ? 'add' : 'delete'](t); e.currentTarget.setAttribute('aria-pressed', String(on)); } }, t)) : h('small', {}, 'Nothing fits, so it stays as it is'))));
      }
      said.textContent = `Looked through ${found.length} of ${plural(ids.length, 'book')}`;
    }
    said.textContent = 'These take the place of the tags your books have now. Click one to leave it out. Books stay in the categories they are in.';
    save.disabled = false;
  } catch (e) { said.textContent = e.message; }
}
