import { api, fail, h, plural } from '../ui.js';
import { idea } from '../ideas.js';

const shown = a => h('li', {}, h('b', {}, a.title), h('p', { class: 'hint' }, a.marked ? `You marked \u201c${a.marked}\u201d and wrote \u201c${a.question}\u201d` : `You wrote \u201c${a.question}\u201d`),
  a.lead && h('p', {}, a.lead), a.quotes.map(([from, words]) => h('div', { class: 'quote' }, words, h('small', {}, from))));

idea('ask', {
  detail: b => {
    if (!b.x?.ask) return null;
    const list = h('ul', { class: 'ask-list' });
    let asked = false;
    return h('details', { class: 'ask', ontoggle: async e => {
      if (!e.target.open || asked) return;
      asked = true;
      try { list.replaceChildren(...(await api(`/api/ideas/ask/${b.id}`)).answers.map(shown)); } catch (x) { asked = false; fail(x); }
    } }, h('summary', {}, `${plural(b.x.ask, 'question')} answered`), list);
  },
});
