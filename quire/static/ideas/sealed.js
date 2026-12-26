import { api, dialog, fail, h, mac, plural } from '../ui.js';
import { app, idea } from '../ideas.js';

const base = '/api/ideas/sealed', seen = new Map();
const put = async (b, path, method, json) => { seen.set(b.id, await api(`${base}/${b.id}${path}`, { method, json })); await app.openDetail(b.id); };
const ask = b => dialog('Let Claude read ahead?', [
  h('p', {}, `This lets the assistant you\u2019ve connected to Quire, such as Claude, read the whole text of ${b.title}. The text goes to the company that runs it.`),
  h('p', {}, 'It can leave notes in the book. You only see how many there are, and each one opens after you\u2019ve read past the last thing it gives away.'),
  h('p', { class: 'hint' }, 'You can stop this at any time in the book\u2019s details. Text it has already read can\u2019t be taken back.'),
], { save: 'Let it read', onsave: () => put(b, '', 'PUT', { on: true }) });
// The title is the book's own words, so it can't close its quotes and go on as if the person had said it.
const named = b => b.title.replace(/["\u201c\u201d\s]+/g, ' ').trim().slice(0, 150);
const say = b => `Use Quire to read ahead in \u201c${b ? named(b) : 'the title of the book'}\u201d and leave me sealed notes. Look for early details that matter later, and set each note to open after its last clue. Don\u2019t tell me anything about the book here.`;
const note = n => h('div', { class: 'sealed-note' }, h('p', { class: 'quote' }, n.sentence), h('p', { class: 'sealed-text' }, n.text));

function part(b) {
  const box = h('div', { class: 'sealed' });
  const draw = v => box.replaceChildren(...[
    (v.allowed || v.sealed || v.opened.length) && h('h3', {}, 'Sealed notes'),
    v.sealed ? h('p', {}, `${plural(v.sealed, 'sealed note')}. ${v.pages === null ? '' : `${v.sealed > 1 ? 'The next' : 'It'} opens ${v.pages ? `in about ${plural(v.pages, 'page')}` : 'soon'}, when you next plug in your Kindle after that.`}`)
      : v.allowed && h('p', { class: 'hint' }, v.opened.length ? 'No more notes are waiting.' : 'No notes yet. Ask Claude for some.'),
    ...v.opened.map(note),
    h('div', { class: 'row-of' }, v.allowed ? [h('button', { onclick: () => setup(b) }, 'What to say to Claude'), h('button', { onclick: () => put(b, '', 'PUT', { on: false }).catch(fail) }, 'Stop Claude reading it')]
      : h('button', { onclick: () => ask(b) }, 'Let Claude read ahead'),
      v.sealed > 0 && h('button', { onclick: () => dialog('Throw away the sealed notes?', h('p', {}, `${plural(v.sealed, 'note')} that you haven\u2019t read will be deleted for good. Notes that have opened stay.`), { save: 'Throw them away', onsave: () => put(b, '/notes', 'DELETE') }) }, 'Throw sealed notes away')),
  ].filter(Boolean));
  if (seen.has(b.id)) draw(seen.get(b.id));
  api(`${base}/${b.id}`).then(v => { seen.set(b.id, v); draw(v); }).catch(() => {});
  return b.formats.some(f => !f.drm) && box;
}

async function setup(b) {
  let line;
  try { line = (await api(`${base}/connect`)).command; } catch (e) { return fail(e); }
  const copy = text => h('div', { class: 'sealed-say' }, h('p', { class: 'quote' }, text), h('button', { type: 'button', onclick: e => { const to = e.currentTarget; navigator.clipboard.writeText(text).then(() => { to.textContent = 'Copied'; }, () => { to.textContent = `Select it and press ${mac ? '\u2318C' : 'Ctrl+C'}`; }); } }, 'Copy'));
  dialog('Sealed notes', [
    h('h3', {}, 'Connect Claude to Quire, once'),
    h('p', {}, 'Open a terminal and run this line. It adds Quire to Claude Code.'),
    copy(line),
    h('p', { class: 'hint' }, 'If it was connected before you turned this on, start Claude again so that it sees the new tools. Other assistants that use MCP work too.'),
    !b && [h('h3', {}, 'Choose the book'), h('p', {}, 'Open a book\u2019s details in Quire and choose \u201cLet Claude read ahead\u201d. Until then no assistant can read its text.')],
    h('h3', {}, 'Say this to Claude'), copy(say(b)),
    h('p', { class: 'hint' }, 'Claude reads the book\u2019s text, so a long book uses a good part of your Claude allowance. What Claude writes while it works may give the story away, so look elsewhere until it\u2019s done.'),
  ].flat().filter(Boolean), { cancel: 'Close', wide: true });
}

idea('sealed', {
  detail: part, setup: () => setup(),
  highlights: b => h('button', { onclick: async () => {
    try {
      const { opened } = await api(`${base}/${b.id}`);
      dialog(`Notes on ${b.title}`, opened.length ? opened.map(note) : h('p', {}, 'No sealed notes have opened for this book yet.'), { cancel: 'Close', wide: true });
    } catch (e) { fail(e); }
  } }, 'Opened notes'),
});
