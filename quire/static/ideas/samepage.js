import { api, dialog, fail, h, plural } from '../ui.js';
import { app, idea } from '../ideas.js';

function choose(d, books) {
  const rows = books.map(b => ({ b, box: h('input', { type: 'checkbox', checked: !b.page }) }));
  const pages = h('input', { type: 'checkbox', checked: true });
  dialog('Put your books back', [
    h('p', { class: 'hint' }, `These were on ${[...new Set(books.map(b => b.from))].join(' and ')}. Quire kept the exact files, so your page and highlights still fit them.`),
    h('div', { class: 'samepage-list' }, rows.map(({ b, box }) => h('label', { class: 'check' }, box, b.title,
      h('span', { class: 'hint' }, b.page ? `Already open on ${d.name}. Tick it to replace the page and highlights it has there with the kept ones.`
        : b.there ? `Already on ${d.name}, but not opened there yet.`
        : [b.percent != null && `${b.percent > 0 && b.percent < 1 ? 'Under 1' : Math.floor(b.percent)}% read`, !b.records && 'No page was kept'].filter(Boolean).join('. ') || 'Not started')))),
    h('label', { class: 'check' }, pages, 'Put back my page, highlights and notes too', h('span', { class: 'hint' }, 'It hasn\u2019t been proven yet that a Kindle opens them at the same page. If yours doesn\u2019t, the books still open as usual, and Quire still has your highlights.')),
  ], { save: 'Send to Kindle', onsave: () => {
    const ids = rows.filter(r => r.box.checked).map(r => r.b);
    if (!ids.length) throw new Error('Select at least one book first.');
    return app.start(`/api/ideas/samepage/${d.id}`, { books: ids.map(b => b.book), over: ids.filter(b => b.page).map(b => b.book), records: pages.checked });
  } });
}

idea('samepage', {
  device: d => {
    if (d.profile !== 'kindle' || d.problem) return null;
    const box = h('div', { class: 'samepage' });
    api(`/api/ideas/samepage/${d.id}`).then(({ books }) => {
      const missing = books.filter(b => !b.page);
      if (missing.length) box.append(h('div', { class: 'way' }, h('div', {}, h('b', {}, 'Put your books back'), h('p', { class: 'hint' }, `${plural(missing.length, 'book')} from ${missing[0].from} ${missing.length === 1 ? 'isn\u2019t' : 'aren\u2019t'} on this Kindle, or not at the page you were on.`)),
        h('div', { class: 'row-of' }, h('button', { onclick: () => choose(d, books) }, 'Choose books'), h('button', { class: 'plain', onclick: () => api(`/api/ideas/samepage/${d.id}/hide`, { method: 'POST', json: {} }).then(() => box.replaceChildren()).catch(fail) }, 'Don\u2019t offer these'))));
    }).catch(() => {});
    return box;
  },
});
