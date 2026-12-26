import { api, coverOf, dialog, fail, h, plural, toast } from '../ui.js';
import { app, idea } from '../ideas.js';
import { pickFile, reportOf, working } from './compare.js';

const check = (b, send) => working('Swap in a better copy', 'Reading the new copy and looking for your highlights in it.', () => api(`/api/ideas/swap/${b.id}/check`, { method: 'POST', ...send }), r => review(b, r));

async function undo(id) {
  try {
    const { problems } = await api(`/api/ideas/swap/${id}/undo`, { method: 'POST', json: {} });
    await app.reload({ keep: true });
    toast('Your earlier copy is back. The other one is in Quire\u2019s trash.', { list: problems });
  } catch (e) { fail(e); }
}

function marksOf({ total, found, close, odd }) {
  if (!total) return h('p', {}, 'You have no highlights in this book, so there are none to lose.');
  const away = total - found - close;
  return h('div', { class: 'swap-marks' },
    h('p', {}, h('b', {}, found === total ? `${total === 1 ? 'Your highlight was' : `All ${total.toLocaleString()} highlights were`} found` : `${found.toLocaleString()} of ${plural(total, 'highlight')} found`),
      close > 0 && ` ${close === 1 ? 'One more is there with small differences.' : `${close} more are there with small differences.`}`, away > 0 && ` ${away === 1 ? 'One isn\u2019t there' : `${away} aren\u2019t there`} in the same words.`),
    odd.length > 0 && h('details', { open: odd.length < 6 }, h('summary', {}, odd.length === 1 ? 'The odd one' : `The ${odd.length} odd ones`),
      odd.map(m => h('div', { class: 'swap-odd' }, h('div', { class: 'quote' }, m.text, h('small', {}, m.note ? `Your highlight, with the note \u201c${m.note}\u201d` : 'Your highlight')),
        m.near ? h('div', { class: 'quote' }, m.near, h('small', {}, m.close ? 'In the new copy, nearly the same' : 'The nearest text in the new copy')) : h('p', { class: 'hint' }, 'The new copy has nothing like it.')))),
    h('p', { class: 'hint' }, 'Every highlight and note stays in Quire either way.'));
}

function review(b, r) {
  const too = r.other && h('input', { type: 'checkbox' }), worse = r.report && (r.report.verdict.better === 'a' || r.report.relation === 'different');
  dialog('Swap in a better copy', [
    h('p', {}, `New copy: ${r.name}`), r.problem && h('p', {}, r.problem),
    h('h3', {}, 'Your highlights'), marksOf(r.marks),
    r.report && h('h3', {}, 'The two copies'), r.report && reportOf(r.report),
    h('h3', {}, 'What changes'),
    h('p', {}, `The ${r.new} becomes this book\u2019s file. ${r.old.length === 1 ? `The ${r.old[0]} you have now goes` : `The files you have now (${r.old.join(', ')}) go`} to Quire\u2019s trash. Title, details, categories, rating and your place stay as they are.`),
    r.new === 'PDF' && !r.old.includes('PDF') && h('p', {}, 'The new copy is a PDF, so its text won\u2019t fit itself to the Kindle\u2019s screen.'),
    h('p', { class: r.kindle ? 'swap-warn' : 'hint' }, r.kindle ? r.again : 'If this book is on a Kindle, the old copy stays there until you send the book again.'),
    too && h('label', { class: 'check' }, too, 'Move the other book to the trash as well', h('span', { class: 'hint' }, 'Its file is used here from now on.')),
  ], { wide: true, save: worse ? 'Swap anyway' : 'Swap in this copy', quiet: worse, onsave: async () => {
    const { problems } = await api(`/api/ideas/swap/${b.id}/do`, { method: 'POST', json: { token: r.token, trash_other: !!too?.checked } });
    await app.reload({ keep: true });
    toast(`${b.title} has its new copy.`, { action: 'Undo', run: () => undo(b.id), list: problems });
  } });
}

function choose(b) {
  const input = h('input', { type: 'search', placeholder: 'Title or author', 'aria-label': 'Find a book in your library' }), list = h('div', { class: 'swap-list' });
  let turn = 0;
  const find = async () => {
    const mine = ++turn;
    try {
      const { books } = await api(`/api/books?${new URLSearchParams({ q: input.value, sort: 'title', limit: 9 })}`);
      if (mine !== turn) return;
      const others = books.filter(x => x.id !== b.id).slice(0, 8);
      list.replaceChildren(...others.map(x => h('div', { class: 'result' }, coverOf(x), h('div', {}, h('b', {}, x.title), h('div', { class: 'hint' }, [x.authors.join(', '), x.formats.map(f => f.format.toUpperCase()).join(', ')].filter(Boolean).join('. '))),
        h('button', { type: 'button', onclick: () => { el.close(); check(b, { json: { other: x.id } }); } }, 'Use this copy'))), others.length ? '' : h('p', { class: 'hint' }, 'No other book matches.'));
    } catch (e) { fail(e); }
  };
  input.addEventListener('input', find);
  const el = dialog('Swap in a better copy', [h('p', {}, `Choose another copy of ${b.title}. Nothing changes until you\u2019ve seen what happens to your highlights.`),
    h('div', {}, h('button', { type: 'button', class: 'primary', onclick: () => pickFile(file => { el.close(); const form = new FormData(); form.append('file', file, file.name); check(b, { form }); }) }, 'Choose a file')),
    h('h3', {}, 'Or use a book from your library'), input, list], { wide: true });
  input.value = b.title.split(/[:(]/)[0].trim();
  find();
}

idea('swap', {
  detailActions: b => h('button', { onclick: () => choose(b) }, 'Swap in a better copy'),
  detail: b => b.x?.swap && h('p', { class: 'hint' }, `You swapped in a new copy on ${new Date(b.x.swap.swapped).toLocaleDateString(undefined, { day: 'numeric', month: 'long' })}. `, h('button', { class: 'link', onclick: () => undo(b.id) }, 'Bring back the old one')),
});
