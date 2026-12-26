import { api, fail, h, toast } from '../ui.js';
import { addIcon, app, idea } from '../ideas.js';

addIcon('words', '<path d="M4 18 8.500 6 13 18M5.600 14h5.800"/><circle cx="17.500" cy="15.300" r="2.700"/><path d="M20.200 12.400V18"/>');
const put = (id, json) => api(`/api/ideas/words/${id}`, { method: 'PUT', json });

async function draw(content) {
  let words;
  try { ({ words } = await api('/api/ideas/words')); } catch (e) { return fail(e); }
  if (app.S.view !== 'words') return;
  if (!words.length) return content.replaceChildren(h('div', { class: 'empty' }, h('h2', {}, 'No words yet'),
    h('p', {}, 'Highlight one, two or three words in a book on your Kindle, then plug it in. They wait here, and the next book you send that uses them links them to the sentence where you met them.')));
  content.replaceChildren(h('div', { class: 'page' }, h('header', {}, h('div', {}, h('h2', {}, 'Words'), h('p', { class: 'hint' }, 'The next book you send that uses one of these links it to its sentence, and to what you write here.'))),
    words.map(w => {
      const meaning = h('input', { value: w.meaning, maxlength: 500, placeholder: 'What it means, in your words', 'aria-label': `What ${w.word} means`,
        onchange: async () => { try { await put(w.id, { meaning: meaning.value }); toast(`Saved for ${w.word}`); } catch (e) { fail(e); } } });
      return h('section', { class: 'words-one' }, h('h3', { lang: w.language || null }, w.word),
        h('p', { class: 'words-said', lang: w.language || null }, w.sentence || 'Quire couldn\u2019t find its sentence. Write what it means, and your next books will show that.'), h('p', { class: 'hint' }, `From ${w.title}`),
        h('div', { class: 'words-row' }, meaning, h('button', { 'aria-label': `Remove ${w.word}`, onclick: async () => {
          try { await put(w.id, { removed: true }); await draw(content); toast(`${w.word} removed`, { action: 'Undo', run: () => put(w.id, { removed: false }).then(() => draw(content)).catch(fail) }); } catch (e) { fail(e); }
        } }, 'Remove')));
    })));
}

idea('words', { nav: () => [{ label: 'Words', icon: 'words', view: 'words' }], views: { words: { title: 'Words', draw } } });
