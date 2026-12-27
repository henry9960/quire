// Picking books for a list: from the library, or from Discover, which gets them first.
import { coverOf as found } from './explore.js';
import { api, coverOf, dialog, fail, h, icon, plural, toast } from './ui.js';

const MOST = 500, AT_ONCE = 20;

// q is what app.js lends. A list is its name, has(book), and put(ids), which puts books on it.
export function picker(q) {
  let first = null;  // what Discover shows before anything is searched for
  const recommended = () => first ||= api('/api/explore/recommended').then(r => [...r.picked, ...r.popular], e => { first = null; throw e; });

  return function pick(list, { fresh = false } = {}) {
    let from = 'library', asked = 0, pause, shown = null, more = 0;
    const picks = new Map(), key = b => b.key ? b.owned ? `own:${b.owned}` : b.key : `own:${b.id}`;
    const search = h('input', { type: 'search', 'aria-label': 'Find books', autocomplete: 'off', spellcheck: 'false', oninput: e => { e.stopPropagation(); clearTimeout(pause); pause = setTimeout(look, from === 'library' ? 120 : 350); }, onkeydown: e => { if (e.key === 'Enter') { e.preventDefault(); clearTimeout(pause); look(); } } });
    const tab = (name, text) => h('button', { type: 'button', 'data-from': name, onclick: () => { from = name; look(); search.focus(); } }, text);
    const tabs = h('div', { class: 'seg', role: 'group', 'aria-label': 'Where to look' }, tab('library', 'Your library'), tab('discover', 'Discover')), grid = h('div', { class: 'offers', role: 'group', 'aria-label': 'Books' });

    function tile(b) {
      const k = key(b), there = !b.key && list.has(b), on = () => picks.has(k), el = h('button', { type: 'button', class: `pickable${on() ? ' on' : ''}`, disabled: there, 'aria-pressed': String(on()), 'aria-label': [b.title, b.authors[0], there && 'on this list already'].filter(Boolean).join(', '), title: b.title, onclick: () => {
        if (!picks.delete(k)) { if (b.key && !b.owned && [...picks.values()].filter(x => x.key && !x.owned).length >= AT_ONCE) return toast(`That\u2019s ${AT_ONCE} from Discover. Add these first.`); picks.set(k, b); }
        el.classList.toggle('on', on()); el.setAttribute('aria-pressed', String(on())); count();
      } }, h('span', { class: 'pic' }, b.key ? found(b) : coverOf(b)), h('b', {}, b.title), h('small', {}, there ? 'On this list' : b.key && b.owned ? 'In your library' : b.authors[0] || ''));
      return el;
    }
    function draw() {
      for (const t of tabs.children) t.setAttribute('aria-pressed', String(t.dataset.from === from));
      search.placeholder = from === 'library' ? 'Search your library' : 'Search for any book';
      grid.setAttribute('aria-busy', String(!shown));
      if (!shown) return grid.replaceChildren(...Array.from({ length: 12 }, () => h('div', { class: 'pickable ghost' }, h('span', { class: 'pic' }), h('i'), h('i'))));
      const none = () => h('div', { class: 'none' }, h('p', {}, from === 'library' ? search.value.trim() ? 'Nothing like that in your library.' : 'Your library has no books yet.' : 'Nothing found. Try fewer words.'), from === 'library' && h('button', { type: 'button', onclick: () => tabs.lastChild.click() }, 'Look in Discover'));
      grid.replaceChildren(...(shown.length ? shown.map(tile) : [none()]), more > 0 && h('p', { class: 'hint' }, `And ${plural(more, 'other book')}. Search to find them.`) || '');
      grid.scrollTop = 0;
    }
    async function look() {
      const mine = ++asked, text = search.value.trim(), put = (books, rest = 0) => { if (mine === asked) { shown = books; more = rest; draw(); } };
      if (from === 'discover') { shown = null; more = 0; } else if (shown?.[0]?.key) shown = null;
      draw();
      try {
        if (from === 'library') { const d = await api(`/api/books?${new URLSearchParams({ q: text || q.posts(), sort: 'added', desc: 1, limit: MOST })}`); return put([...d.books].sort((a, b) => list.has(a) - list.has(b)), d.total - d.books.length); }
        if (!text) return put(await recommended());
        const ask = `/api/explore?q=${encodeURIComponent(text)}`, quick = await api(`${ask}&quick=1`).then(r => r.books, () => []);
        if (quick.length) put(quick);
        const all = (await api(ask)).books, had = new Set(quick.map(b => b.key)), rest = all.filter(b => !had.has(b.key));
        if (mine !== asked) return;
        if (!quick.length) put(all); else if (rest.length) { shown = [...quick, ...rest]; grid.append(...rest.map(tile)); }  // what is there already stays where it is
      } catch (e) { if (mine === asked && !shown) put([]); if (mine === asked) fail(e); }
    }
    async function add() {
      const all = [...picks.values()], away = all.filter(b => b.key && !b.owned), here = all.filter(b => !away.includes(b)).map(b => b.key ? b.owned : b.id);
      if (!all.length) return false;
      if (away.length && !await q.ready()) throw new Error('Books from Discover come from Z-Library. Add your login there, and then press Add again.');
      if (here.length) await list.put(here);
      if (away.length) q.gather(away, id => list.put([id]));
      toast(away.length ? `${here.length ? `${plural(here.length, 'book')} added to ${list.name}. ` : ''}Getting ${plural(away.length, here.length ? 'more book' : 'book')}. ${away.length > 1 ? 'Each goes' : 'It goes'} on the list when it\u2019s here.` : `${plural(here.length, 'book')} added to ${list.name}`);
    }
    const el = dialog(fresh ? `Pick books for ${list.name}` : `Add to ${list.name}`, h('div', { class: 'picker' }, h('div', { class: 'where' }, tabs, h('label', { class: 'look' }, icon('search'), search)), grid),
      { save: 'Add', wide: true, cancel: fresh ? 'Skip' : 'Cancel', onsave: add, left: h('button', { type: 'button', class: 'plain', onclick: () => { el.close(); q.files(list); } }, icon('plus'), 'Add files') });
    const ok = el.querySelector('footer [type=submit]'), count = () => { ok.textContent = picks.size ? `Add ${plural(picks.size, 'book')}` : 'Add'; ok.disabled = !picks.size; };
    count(); look(); search.focus();
    return el;
  };
}
