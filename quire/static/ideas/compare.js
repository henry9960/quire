import { api, dialog, fail, h, plural } from '../ui.js';
import { idea } from '../ideas.js';

const BOOKS = '.epub,.azw3,.azw,.mobi,.prc,.pdf,.fb2,.docx,.txt,.html,.htm';

// Asks for one file. Nothing happens when the person closes the window without choosing.
export function pickFile(then) {
  const input = h('input', { type: 'file', hidden: true, accept: BOOKS, onchange: () => { if (input.files[0]) then(input.files[0]); input.remove(); } });
  document.body.append(input);
  input.click();
}

// Shows `title` while the work asked for by `begin` runs, then what `show(result)` returns. Closing it stops the work.
export async function working(title, hint, begin, show) {
  const line = h('p', { role: 'status' }, hint), bar = h('progress', { max: 100, value: 0, 'aria-label': title }), box = h('div', { class: 'compare-wait' }, line, bar);
  const el = dialog(title, box, { wide: true });
  let open = true, job = null;
  const stop = () => job && api(`/api/jobs/${job.id}/cancel`, { method: 'POST', json: {} }).catch(() => {});
  el.addEventListener('close', () => { if (open) { open = false; stop(); } });
  try {
    ({ job } = await begin());
    if (!open) stop();
    while (open && ['waiting', 'running'].includes(job.state)) {
      bar.value = job.percent;
      line.textContent = job.state === 'waiting' ? 'Waiting for earlier work to finish.' : job.current || hint;
      await new Promise(r => setTimeout(r, 300));
      job = (await api(`/api/jobs?ids=${job.id}`)).jobs[0] || { state: 'failed', error: 'That work was lost. Try again.' };
    }
    if (!open) return;
    open = false;
    el.close();
    if (job.state === 'cancelled') return;
    if (job.state === 'failed') throw new Error(job.error);
    show(job.results[0]);
  } catch (e) { open = false; if (el.open) el.close(); fail(e); }
}

const side = (r, s) => {
  const x = r[s], e = x.errors, rows = [
    ['Words', x.words.toLocaleString()], ['Chapters', x.chapters.toLocaleString()],
    ['Pictures', x.pictures === null ? 'Not counted' : x.pictures.toLocaleString()],
    e && ['Scanning errors', e.count ? `${e.count.toLocaleString()}, or ${e.rate} in every 10,000 words` : 'None found'],
  ].filter(Boolean);
  return h('section', { class: 'compare-side' }, h('h3', {}, x.name, r.verdict.better === s && h('span', { class: 'badge read' }, 'Better')),
    h('p', { class: 'hint' }, [x.title, x.formats?.join(', ').toUpperCase(), x.added && `added ${new Date(x.added).toLocaleDateString()}`].filter(Boolean).join(', ')),
    h('dl', {}, rows.flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])),
    e?.examples.length > 0 && h('ul', { 'aria-label': 'Examples of scanning errors' }, e.examples.map(m => h('li', {}, h('b', {}, m.kind), ' ', m.text || `\u201c${m.word}\u201d`, m.maybe && h('small', { class: 'hint' }, ` Probably \u201c${m.maybe}\u201d`)))));
};

// What two copies have against each other. Used by "Swap in a better copy" too.
export const reportOf = r => h('div', { class: 'compare' },
  h('p', { class: 'compare-verdict' }, r.verdict.text),
  h('ul', { class: 'compare-found' }, r.findings.map(f => h('li', {}, f.text, f.items.length > 0 && h('ul', {}, f.items.slice(0, 12).map(t => h('li', {}, t)), f.items.length > 12 && h('li', {}, `And ${f.items.length - 12} more`))))),
  r.pair.length > 0 && h('div', {}, h('h3', {}, 'The same moment in both'), r.pair.map((t, i) => h('div', { class: 'quote' }, t, h('small', {}, r['ab'[i]].name)))),
  h('div', { class: 'compare-sides' }, side(r, 'a'), side(r, 'b')));

const show = found => dialog('Which copy is better?', reportOf(found.report), { cancel: 'Close', wide: true });
const compare = begin => working('Which copy is better?', 'Reading both copies.', begin, show);

idea('compare', {
  bulk: ids => ids.length === 2 && h('button', { onclick: () => compare(() => api(`/api/ideas/compare/${ids[0]}/with/${ids[1]}`, { method: 'POST', json: {} })) }, 'Which copy is better?'),
  detailActions: b => b.formats.some(f => !f.drm && f.format !== 'kfx') && h('button', { onclick: () => pickFile(file => {
    const form = new FormData();
    form.append('file', file, file.name);
    compare(() => api(`/api/ideas/compare/${b.id}/file`, { method: 'POST', form }));
  }) }, 'Compare with another copy'),
});
