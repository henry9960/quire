import { api, fail, h, icon, toast } from '../ui.js';
import { addIcon, app, idea, on } from '../ideas.js';

addIcon('tasting', '<path d="M8 3h8l1 6a5 5 0 0 1-10 0z"/><path d="M12 14v7M8.500 21h7"/>');

// The openings are found in the background. Then the small book goes to a Kindle that is plugged in, or waits for one.
async function make(ids) {
  try {
    const { job } = await api('/api/ideas/tasting', { method: 'POST', json: ids ? { ids } : {} });
    app.after.set(job.id, async () => {
      const { tastings } = await api('/api/ideas/tasting').catch(() => ({ tastings: [] }));
      if (tastings[0]?.state !== 'waiting') return;
      if (on('tasting')) app.go('tasting');
      if (tastings[0].missed.length) toast('Quire couldn\u2019t find where the story starts in these, so they were left out.', { list: tastings[0].missed });
      const sent = await api('/api/ideas/tasting/send', { method: 'POST', json: {} }).catch(fail);
      if (sent?.job) app.track(sent.job); else if (sent) toast('It goes to your Kindle the next time you plug it in.');
    });
    app.track(job);
  } catch (e) { fail(e); }
}

const WHERE = { waiting: 'Goes to your Kindle when you plug it in', sent: 'On your Kindle', leaving: 'Comes off your Kindle when you plug it in' };
async function draw(content) {
  const { tastings } = await api('/api/ideas/tasting');
  if (app.S.view !== 'tasting') return;
  const change = async (path, method) => { try { await api(path, { method, json: {} }); await draw(content); } catch (e) { fail(e); } };
  const mine = h('button', { class: 'primary', onclick: () => make() }, 'Pick five for me');
  const how = h('p', { class: 'hint tasting-how' }, 'Quire picks five unread books by different authors. To choose them yourself, select three to five books in All books, then Blind tasting.');
  if (!tastings.length) {
    return content.replaceChildren(h('div', { class: 'empty' }, h('h2', {}, 'Nothing to taste yet'), h('p', {}, 'Get the openings of a few unread books in one small Kindle book, with letters instead of titles. Highlight the one you want to carry on with, and the whole book follows.'), mine, how));
  }
  const line = (t, o) => h('div', { class: `tasting-one${t.picked === o.name ? ' chosen' : ''}` }, h('b', { class: 'tasting-letter' }, o.name),
    h('div', {}, t.told && h('div', { class: 'row-of' }, o.book ? h('button', { class: 'link', onclick: () => app.openDetail(o.book).catch(fail) }, o.title) : h('span', {}, o.title), h('span', { class: 'hint' }, [o.authors.join(', '), !o.book && 'no longer in your library'].filter(Boolean).join(', ')), t.picked === o.name && h('span', { class: 'badge' }, 'You chose this')),
      h('p', {}, `${o.first}\u2026`)));
  content.replaceChildren(h('div', { class: 'page' }, h('header', {}, h('h2', {}, 'Blind tasting'), mine), how,
    tastings.map(t => h('section', {}, h('header', { class: 'tasting-head' }, h('h3', {}, t.title), h('div', { class: 'row-of' }, h('span', { class: 'hint' }, WHERE[t.state] || new Date(t.made).toLocaleDateString()),
      !t.told && h('button', { onclick: () => change(`/api/ideas/tasting/${t.id}/show`, 'POST') }, 'Show me now'),
      ['waiting', 'sent'].includes(t.state) && h('button', { onclick: () => change(`/api/ideas/tasting/${t.id}`, 'DELETE') }, t.state === 'sent' ? 'Take it off the Kindle' : 'Don\u2019t send it'))),
    t.openings.map(o => line(t, o))))));
}

idea('tasting', {
  nav: () => [{ label: 'Blind tasting', icon: 'tasting', view: 'tasting' }],
  views: { tasting: { title: 'Blind tasting', draw } },
  bulk: ids => ids.length >= 3 && ids.length <= 5 && h('button', { onclick: () => make(ids) }, icon('tasting'), 'Blind tasting'),
  synced: () => { if (app.S.view === 'tasting') draw(app.content).catch(fail); },
});
