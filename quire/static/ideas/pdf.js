import { api, dialog, fail, h, plural, toast } from '../ui.js';
import { app, idea } from '../ideas.js';

const SHOWN = 200;

// Shows `title` while the work asked for by `begin` runs, then what `show(result)` returns. Closing it stops the work.
async function working(title, hint, begin, show) {
  const line = h('p', { role: 'status' }, hint), bar = h('progress', { max: 100, value: 0, 'aria-label': title }), box = h('div', { class: 'pdf-wait' }, line, bar);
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

// One page beside the words Quire read from it, and the choice between the two.
async function look(b, n, kinds, read, changed) {
  try {
    const p = await api(`/api/ideas/pdf/${b.id}/page/${n}`), usual = read(n) ? 'text' : p.kind, now = kinds[n] || usual;
    const flip = to => { if (to === usual) delete kinds[n]; else kinds[n] = to; el.close(); changed(); };
    const el = dialog(`Page ${n}`, [
      h('p', {}, now === 'picture' ? `This page goes in as a picture. ${kinds[n] ? 'You chose that.' : p.reason}` : now === 'blank' ? 'This page is blank, so it\u2019s left out.' : `This page goes in as text.${kinds[n] ? ' You chose that.' : read(n) ? ' A machine read it from the scan, so compare it with the picture.' : ''}`),
      h('div', { class: 'pdf-page' }, h('img', { src: p.picture, alt: `Page ${n} of the PDF` }),
        h('div', { class: 'pdf-text', tabIndex: 0, role: 'region', 'aria-label': 'The text of this page' }, h('h3', {}, 'As text'), p.text.length ? p.text.map(t => h('p', {}, t)) : h('p', { class: 'hint' }, 'Quire found no text on this page.'))),
      now === 'picture' ? p.text.length > 0 && h('div', {}, h('button', { type: 'button', onclick: () => flip('text') }, 'Use its text')) : h('div', {}, h('button', { type: 'button', onclick: () => flip('picture') }, 'Keep it as a picture')),
    ], { cancel: 'Back', wide: true });
  } catch (e) { fail(e); }
}

function review(b, r) {
  // Scanned pages with words in them are one choice for the whole book. Single pages can still differ.
  const scans = new Set(r.scan);
  let useText = scans.size > 0;
  const read = n => useText && scans.has(+n);
  const kinds = {}, box = h('div', { class: 'pdf-review' });
  const number = h('input', { type: 'number', min: 1, max: r.pages, value: 1, 'aria-label': 'Page number' });
  const open = n => look(b, n, kinds, read, draw);
  const go = () => { const n = Math.round(+number.value); if (n >= 1 && n <= r.pages) open(n); else toast(`This PDF has pages 1 to ${r.pages.toLocaleString()}.`); };
  number.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); go(); } });
  const pick = h('div', { class: 'row-of' }, h('span', {}, 'Look at page'), number, h('button', { type: 'button', onclick: go }, 'Show'));
  const way = (use, title, hint) => h('label', { class: 'pdf-way' },
    h('input', { type: 'radio', name: 'pdf-scan', checked: use === useText, onchange: () => { useText = use; for (const n of scans) delete kinds[n]; draw(); } }),
    h('span', {}, h('b', {}, title), h('span', { class: 'hint' }, hint)));
  const choice = scans.size > 0 && h('fieldset', { class: 'pdf-ways' }, h('legend', {}, 'This PDF is a scan'),
    way(true, 'Use the text in the scan', 'A machine read it, so some words will be wrong or run together. Pages with tables, charts or hardly any words stay pictures.'),
    way(false, 'Keep every page as a picture', 'Nothing is misread, but the letters can\u2019t be made larger.'));
  function draw() {
    const was = new Map(r.pictures.filter(p => !read(p.n)).map(p => [p.n, p])), extra = Object.keys(kinds).filter(n => !was.has(+n)).map(n => ({ n: +n, reason: 'You chose this.', words: true }));
    const rows = [...was.values(), ...extra].sort((x, y) => x.n - y.n), kept = rows.filter(p => kinds[p.n] !== 'text').length;
    const text = r.pages - r.blank - kept;
    box.replaceChildren(...[
      h('p', { class: 'pdf-sum', role: 'status' }, `${plural(text, 'page')} as text, ${kept.toLocaleString()} kept as ${kept === 1 ? 'a picture' : 'pictures'}`, r.blank > 0 && `, ${plural(r.blank, 'blank page')} left out`),
      !text && h('p', {}, 'Every page would be a picture, so a new copy would be no better than the PDF. Keep the PDF, or look for another edition of this book.'),
      rows.length > 0 && h('ul', { class: 'pdf-list', 'aria-label': 'Pages kept as pictures' }, rows.slice(0, SHOWN).map(p => {
        const asText = kinds[p.n] === 'text';
        return h('li', {}, h('span', {}, h('b', {}, `Page ${p.n}`), ' ', asText ? 'Goes in as text. You chose that.' : p.reason),
          h('button', { type: 'button', class: 'link', 'aria-label': `Look at page ${p.n}`, onclick: () => open(p.n) }, 'Look'),
          p.words && h('button', { type: 'button', class: 'link', 'aria-label': asText || !was.has(p.n) ? `Change page ${p.n} back` : `Use the text of page ${p.n}`, onclick: () => {
            if (kinds[p.n]) delete kinds[p.n]; else kinds[p.n] = 'text';
            draw();
          } }, kinds[p.n] ? 'Change back' : 'Use its text'));
      })),
      rows.length > SHOWN && h('p', { class: 'hint' }, `And ${(rows.length - SHOWN).toLocaleString()} more. Use the box below to look at any page.`),
    ].filter(Boolean));
  }
  draw();
  dialog('Make a reflowing copy', [choice, box, pick,
    h('p', { class: 'hint' }, 'The text keeps its paragraphs, headings and footnotes, and page numbers are left out. The PDF stays in Quire. From then on your Kindle gets the new copy.'),
    r.kindle && h('p', { class: 'hint' }, 'A PDF that is already on your Kindle stays there. Remove it from the Kindle yourself if you no longer want it.'),
  ], { wide: true, save: 'Make the copy', onsave: () => {
    working('Make a reflowing copy', 'Writing the new copy.', () => api(`/api/ideas/pdf/${b.id}/make`, { method: 'POST', json: { seen: r.seen, kinds: { ...(useText && Object.fromEntries(r.scan.map(n => [n, 'text']))), ...kinds } } }), async done => {
      await app.reload({ keep: true });
      toast(`${b.title} has a reflowing copy, with ${plural(done.text, 'page')} as text and ${plural(done.pictures, 'picture page')}.`);
    });
  } });
}

const start = b => working('Make a reflowing copy', 'Reading the pages.', () => api(`/api/ideas/pdf/${b.id}/look`, { method: 'POST', json: {} }), r => review(b, r));

idea('pdf', {
  detailActions: b => b.formats.some(f => f.format === 'pdf' && !f.drm) && b.formats.every(f => f.format === 'pdf' || f.made) && h('button', { onclick: () => start(b) }, 'Make a reflowing copy'),
});
