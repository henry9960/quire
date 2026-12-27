// What a person keeps from the web: the sites they follow, and the pages they saved to read later.
import { addIcon } from './ideas.js';
import { BLOGS } from './lists.js';
import { hue, postFront } from './postfronts.js';
import { api, dialog, fail, h, icon, openOutside, plural, sideways, toast } from './ui.js';

addIcon('feed', '<path d="M5 11a8 8 0 0 1 8 8M5 5a14 14 0 0 1 14 14"/><circle cx="6.200" cy="17.800" r="1.400"/>');
addIcon('later', '<circle cx="12" cy="12" r="8.500"/><path d="M12 7.500V12l3 2"/>');

const YEAR = 365, MONTH = 31;  // days that a post is new for
const minutes = (words, speed) => words ? Math.max(1, Math.round(words / speed)) : 0;
const takes = m => !m ? '' : m < 60 ? `${m} min` : `${Math.floor(m / 60)} hr${m % 60 ? ` ${m % 60} min` : ''}`;
function day(date) {
  if (!date) return '';
  const d = new Date(date), days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 864e5);
  return days <= 0 ? 'Today' : days === 1 ? 'Yesterday' : days < 7 ? d.toLocaleDateString(undefined, { weekday: 'long' }) : d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: days < 300 ? undefined : 'numeric' });
}

// q is what app.js lends.
export function webReads(q) {
  const { S } = q, at = { site: null, news: null }, speed = () => S.facets?.speed || 240;

  // -- a page becomes a book ------------------------------------------------------------
  // keep: it also goes on the list to read later. Gives the book, once it is there.
  async function turn(url, keep) {
    const { job } = await api('/api/later', { method: 'POST', json: { url, keep } });
    for (;;) {
      await new Promise(r => setTimeout(r, 250));
      const [j] = (await api(`/api/jobs?ids=${job.id}`)).jobs, done = j?.results[0];
      if (!j || j.state === 'failed') throw new Error(j?.error || 'That page couldn\u2019t be fetched.');
      if (j.state === 'waiting' || j.state === 'running') continue;
      if (!done?.ok) throw new Error(done?.message || 'That page couldn\u2019t be fetched.');
      return done.book;
    }
  }
  async function busy(el, text, work) {
    const was = [...el.childNodes]; el.disabled = true; el.replaceChildren(text);
    try { return await work(); } catch (e) { fail(e); } finally { el.disabled = false; el.replaceChildren(...was); }
  }
  const see = p => { p.new = false; api('/api/following/seen', { method: 'POST', json: { urls: [p.url] } }).catch(() => {}); };
  const tiles = p => document.querySelectorAll(`#content [data-post="${p.key}"]`);
  const again = p => { tiles(p).forEach(el => el.replaceWith(post(at.news, p))); if (S.found === p) q.show(p); };
  // While a page is fetched its cover turns, and the button that was pressed in the panel says so.
  async function doing(p, name, text, work) {
    if (p.busy) return;
    const el = S.found === p && document.querySelector(`#detail .${name}`);
    p.busy = true; tiles(p).forEach(x => x.setAttribute('aria-busy', 'true')); if (el) { el.disabled = true; el.textContent = text; }
    try { await work(); } catch (e) { fail(e); } finally { p.busy = false; again(p); }
  }
  const open = p => doing(p, 'reads', 'Opening\u2026', async () => { p.book ||= await turn(p.url, false); see(p); await q.read(p.book); });
  const keep = p => doing(p, 'keeps', 'Saving\u2026', async () => { p.book = await turn(p.url, true); p.kept = true; see(p); toast(`${p.title} is in ${BLOGS}`); });
  // It becomes a book first, and then goes where every other book goes.
  const send = p => doing(p, 'sends', 'Getting it\u2026', async () => { p.book ||= await turn(p.url, false); see(p); q.send([p.book]); });

  // -- following ---------------------------------------------------------------------------
  async function news(look) {
    at.news = look ? await api('/api/following/check', { method: 'POST', json: {} }) : await api('/api/following');
    for (const p of at.news.posts) p.post = true;
    if (S.found?.post) S.found = at.news.posts.find(p => p.key === S.found.key) || S.found;
    return at.news;
  }
  function followDialog() {
    const input = h('input', { type: 'text', placeholder: 'https://', 'aria-label': 'Address of the site', spellcheck: 'false', autocomplete: 'off' });
    dialog('Follow a site', [h('label', { class: 'field' }, h('span', {}, 'Address of a blog, newsletter or magazine'), input, h('small', { class: 'hint' }, 'Any page of it will do, and so will a writer\u2019s profile on Substack. New posts then arrive here by themselves. Sites that charge only give what\u2019s public.'))],
      { save: 'Follow', onsave: async () => { const { id } = await api('/api/following', { method: 'POST', json: { url: input.value } }); at.site = null; const d = await news(), s = d.sites.find(x => x.id === id); q.again(); if (s) setTimeout(() => nameDialog(d, s, true)); } });
  }
  // What a site is called here. The cover beside it shows the name as it is typed. fresh: it was followed a moment ago.
  function nameDialog(d, s, fresh) {
    const name = h('input', { value: s.name, maxlength: 80, spellcheck: 'false', autocomplete: 'off' }), p = d.posts.find(x => x.site === s.id), cover = p && h('div', { class: 'front-of', 'aria-hidden': 'true' });
    const show = () => cover?.replaceChildren(postFront(p, { ...s, name: name.value.trim() || s.own }));
    name.addEventListener('input', show); show();
    dialog(fresh ? `You follow ${s.name}` : 'Rename site', h('div', { class: 'naming' }, cover, h('label', { class: 'field' }, h('span', {}, 'Name in Quire'), name, h('small', { class: 'hint' }, `Call it what you like. Leave it empty for its own name, ${s.own}.`))),
      { save: 'Save name', cancel: fresh ? 'Keep this name' : 'Cancel', onsave: async () => { if (name.value.trim() !== s.name) { await api(`/api/following/${s.id}`, { method: 'PUT', json: { name: name.value } }); q.again(); } } });
    name.select();
  }
  const unfollow = s => dialog(`Stop following \u201c${s.name}\u201d?`, h('p', {}, 'Posts you opened or saved stay in your library.'), { save: 'Stop following', onsave: async () => { await api(`/api/following/${s.id}`, { method: 'DELETE' }); at.site = null; q.again(); } });
  const named = (d, id) => d.sites.find(s => s.id === id)?.name || '';
  const nobody = () => h('div', { class: 'empty' }, h('h2', {}, 'Follow the sites you like'), h('p', {}, 'Add a blog, newsletter or magazine, and its new posts arrive here, ready to read like a book.'), h('button', { class: 'primary', onclick: followDialog }, 'Follow a site'));
  const facts = p => [day(p.date), p.words && `${takes(minutes(p.words, speed()))} read`].filter(Boolean).join(', ');

  const front = (d, p) => postFront(p, d.sites.find(s => s.id === p.site));
  const dot = s => h('span', { class: 'site-dot', style: { '--h': hue(s) }, 'aria-hidden': 'true' });
  const post = (d, p) => h('article', { class: `post${p.new ? ' new' : ''}${S.found === p ? ' on' : ''}`, 'data-post': p.key, 'aria-busy': p.busy ? 'true' : null },
      h('button', { class: 'front-of', title: p.title, 'aria-label': `${p.title}, from ${named(d, p.site)}${p.new ? ', new' : ''}`, onclick: () => q.show(p), ondblclick: () => open(p) }, front(d, p), h('span', { class: 'turning', 'aria-hidden': 'true' })), h('small', {}, facts(p)));
  // The panel at the side, laid out as it is for a book.
  function draw(box, p) {
    const d = at.news, site = named(d, p.site), others = d.posts.filter(x => x.site === p.site && x !== p).slice(0, 12), about = p.about.length > 330 ? `${p.about.slice(0, 320).replace(/\s+\S*$/, '')}\u2026` : p.about;
    if (p.new) see(p);
    for (const el of document.querySelectorAll('.post')) { el.classList.toggle('on', el.dataset.post === p.key); if (el.dataset.post === p.key) el.classList.remove('new'); }
    box.replaceChildren(...[h('div', { class: 'top' }), h('div', { class: 'hero' }, h('div', { class: 'back', 'aria-hidden': 'true' }, front(d, p)), h('div', { class: 'front', 'data-post': p.key }, h('button', { class: 'front-of', 'aria-label': `Read ${p.title}`, title: 'Read it', onclick: () => open(p) }, front(d, p))),
        h('div', { class: 'who' }, h('h2', {}, p.title), h('p', { class: 'by' }, h('button', { class: 'link', onclick: () => { at.site = p.site; q.redraw(); } }, site)), h('p', { class: 'sub' }, facts(p)))),
      h('div', { class: 'main-actions' }, h('button', { class: 'reads', onclick: () => open(p) }, 'Read'), p.sent ? h('span', { class: 'aboard' }, icon('check'), 'On your Kindle') : h('button', { class: 'sends primary', onclick: () => send(p) }, 'Send to Kindle'),
        h('button', { class: 'keeps', disabled: p.kept, onclick: () => keep(p) }, icon(p.kept ? 'check' : 'later'), p.kept ? `In ${BLOGS}` : 'Read later')),
      about && h('blockquote', { class: 'opening' }, h('p', {}, about)),
      others.length > 0 && h('section', { class: 'row-of-posts' }, h('h3', {}, `More from ${site}`), sideways(h('div', {}, others.map(x => h('button', { class: 'front-of', 'data-post': x.key, title: x.title, 'aria-label': x.title, onclick: () => q.show(x) }, front(d, x)))))),
      h('button', { class: 'outside', onclick: () => openOutside(p.url) }, 'Open in your browser')].filter(Boolean));
  }

  function feed(d) {
    const days = p => p.date ? Math.round((new Date().setHours(0, 0, 0, 0) - new Date(p.date).setHours(0, 0, 0, 0)) / 864e5) : null;
    const fresh = d.posts.filter(p => p.new && days(p) <= MONTH), shown = (at.site === 'new' ? fresh : d.posts.filter(p => at.site ? p.site === at.site : days(p) <= YEAR)).slice(0, 120), one = d.sites.find(s => s.id === at.site);
    const to = id => { at.site = id; q.redraw(); }, pick = (id, ...kids) => h('button', { 'aria-pressed': String(at.site === id), onclick: () => to(id) }, kids);
    const grid = posts => h('div', { class: 'post-grid' }, posts.map(p => post(d, p)));
    const age = p => { if (!p.date) return 'Without a date'; const n = days(p); return n < 2 ? 'Today and yesterday' : n < 7 ? 'This week' : n <= MONTH ? 'The last month' : new Date(p.date).getFullYear() === new Date().getFullYear() ? 'Earlier this year' : 'Last year'; };
    const parts = at.site ? grid(shown) : [...new Set(shown.map(age))].map(k => h('section', { class: 'post-part' }, h('h2', {}, k), grid(shown.filter(p => age(p) === k))));
    return [h('div', { class: 'sites' }, sideways(h('div', { class: 'strip' }, pick(null, 'All'), fresh.length > 0 && pick('new', 'New', h('i', {}, String(fresh.length))), d.sites.map(s => { const b = pick(s.id, dot(s), s.name); b.dataset.site = s.id; return b; }))),
        one && h('div', { class: 'about-site' }, one.problem ? h('span', { title: one.problem }, one.problem) : h('button', { class: 'link', title: 'Open in your browser', onclick: () => openOutside(one.url) }, one.url.replace(/^https?:\/\//, '').replace(/\/$/, '')), h('button', { class: 'plain', onclick: () => nameDialog(d, one) }, icon('pencil'), 'Rename'), h('button', { class: 'plain', onclick: () => unfollow(one) }, 'Stop following'))),
      shown.length ? parts : h('p', { class: 'hint' }, at.site === 'new' ? 'You\u2019ve seen everything. New posts arrive here by themselves.' : at.site ? 'This site has no posts yet.' : 'Nothing was posted in the past year. Open a site to see its older posts.')];
  }
  // Pictures arrive in the background, and each is put in its place without drawing the rest again.
  let looking = 0;
  function pictures(d, tries = 12) {
    clearTimeout(looking);
    if (d.pictures && tries) looking = setTimeout(async () => {
      if (S.view !== 'following' || at.news !== d) return;
      const now = await api('/api/following').catch(() => null);
      if (!now || at.news !== d) return;
      const art = new Set(now.posts.filter(p => p.art).map(p => p.key));
      for (const p of d.posts) if (!p.art && art.has(p.key)) { p.art = true; again(p); }
      d.pictures = now.pictures; pictures(d, tries - 1);
    }, 1500);
  }
  async function drawFollowing(content) {
    const d = await news();
    if (S.view !== 'following') return;
    if (at.site && at.site !== 'new' && !d.sites.some(s => s.id === at.site)) at.site = null;
    q.tools(h('button', { onclick: e => busy(e.currentTarget, 'Looking\u2026', async () => { await news(true); q.redraw(); }), disabled: !d.sites.length }, 'Check for new posts'), h('button', { onclick: followDialog }, 'Follow a site'));
    content.replaceChildren(h('div', { class: 'following' }, d.sites.length ? feed(d) : nobody()));
    pictures(d);
  }
  function postMenu(el, item, line) {
    const p = at.news?.posts.find(x => x.key === el.dataset.post), s = p && at.news.sites.find(x => x.id === p.site);
    return p ? [h('div', { class: 'about-it' }, h('div', {}, h('b', {}, p.title), h('small', {}, s.name))), line(),
      item('reader', 'Read', () => open(p)), item('send', p.sent ? 'Send to Kindle again' : 'Send to Kindle', () => p.sent ? q.send([p.book]) : send(p)), !p.kept && item('later', 'Read later', () => keep(p)), line(),
      item('open', 'Open in your browser', () => openOutside(p.url)), item('feed', `Only ${s.name}`, () => { at.site = s.id; q.redraw(); }), item('trash', 'Stop following', () => unfollow(s), 'danger')].filter(Boolean) : [];
  }

  function siteMenu(el, item, line) {
    const s = at.news?.sites.find(x => x.id === el.dataset.site);
    return s ? [item('pencil', 'Rename', () => nameDialog(at.news, s)), item('open', 'Open in your browser', () => openOutside(s.url)), line(), item('trash', 'Stop following', () => unfollow(s), 'danger')] : [];
  }

  // -- read later --------------------------------------------------------------------------
  // How saving from a browser works, shown rather than told: a small browser in which the button is pressed.
  function howTo(save) {
    const code = async () => { const at = save.split('/save')[0], k = save.split('k=')[1]; try { await navigator.clipboard.writeText(`javascript:(()=>{open('${at}/save?k=${k}&u='+encodeURIComponent(location.href),'quire','popup,width=440,height=190')})()`); toast('Copied. Make a new bookmark and paste it as the address'); } catch { fail(new Error('Copying didn\u2019t work.')); } };
    const film = h('div', { class: 'film', 'aria-hidden': 'true' }, h('div', { class: 'tab' }, h('i'), h('i'), h('i'), h('span', {}, 'a-page-you-like.com')), h('div', { class: 'marks-bar' }, h('span', {}, 'News'), h('span', {}, 'Recipes'), h('span', { class: 'ours' }, icon('mark'), 'Save to Quire')),
      h('div', { class: 'words' }, h('b'), h('s'), h('s'), h('s'), h('s')), h('div', { class: 'said' }, h('span', {}, icon('check')), h('div', {}, h('b', {}, 'Saved to Quire'), h('small', {}, 'A page you like, 7 min read'))), h('div', { class: 'hand' }));
    dialog('Save pages from your browser', [film, h('p', {}, 'Quire puts a button on your browser\u2019s bookmarks bar. Press it on any page, and the page waits in Blogs to read.'),
      h('p', { class: 'hint' }, 'It works in Chrome, Edge, Firefox and Safari, while Quire is open. Set it up once in each browser you use.'), h('div', { class: 'row-of' }, h('button', { type: 'button', class: 'primary', onclick: () => openOutside(save) }, 'Set it up in my browser'), h('button', { type: 'button', onclick: code }, 'Copy it instead'))], { save: null, cancel: 'Close' });
  }
  const later = () => api('/api/later');
  // Pages that were saved have a list of their own, so they aren't also among the books and the lists.
  function apart(list, d) {
    const own = new Set(d.books.map(b => b.id)), wants = d.books.filter(b => b.status === 'want').length;
    for (const p of list.parts) if (p.key === 'want') { p.ids = p.ids.filter(i => !own.has(i)); p.total -= wants; for (const [c, ids] of Object.entries(p.folders || {})) { p.folders[c] = ids.filter(i => !own.has(i)); if (!p.folders[c].length) delete p.folders[c]; } }
    return { ...list, parts: list.parts.filter(p => !p.id || p.id !== d.list) };
  }
  const setUp = async () => { try { howTo((await later()).save); } catch (e) { fail(e); } };
  const nav = () => [['Following', 'following', 'feed']];
  const view = name => name === 'following' ? { title: 'Following', draw: drawFollowing } : null;
  return { nav, view, draw, later, apart, setUp, postMenu, siteMenu, forget: () => { at.news = null; } };
}
