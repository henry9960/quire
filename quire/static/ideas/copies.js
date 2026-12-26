import { api, dialog, fail, h, plural, size } from '../ui.js';
import { addIcon, app, idea } from '../ideas.js';

addIcon('copies', '<rect x="8.500" y="8.500" width="12" height="12" rx="2"/><path d="M15.500 8.500v-3a2 2 0 0 0-2-2h-8a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h3"/>');
const url = '/api/ideas/copies';
// Follow a job, then look at the page again.
const follow = async (path, options, then) => {
  const { job } = await api(path, options);
  app.after.set(job.id, ids => { then?.(ids); if (app.S.view === 'copies') draw(app.content).catch(fail); });
  app.track(job);
  if (app.S.view === 'copies') draw(app.content).catch(fail);
};
const run = (...args) => follow(...args).catch(fail);

function choose() {
  const [input, el] = app.folderField('USB stick or folder', 'Such as E:\\ or a folder inside OneDrive, Dropbox or Google Drive. Quire makes a folder called Quire copy there. Everything goes into it, including your notes and your email address, so choose a place that is yours.');
  input.setAttribute('aria-label', 'USB stick or folder');
  dialog('Choose a place for the second copy', el, { save: 'Keep a copy here', onsave: () => follow(url, { method: 'PUT', json: { path: input.value } }).then(() => { if (app.S.view !== 'copies') app.go('copies'); }) });
}

function open(start) {
  const [from, a] = app.folderField('The copy', 'The folder called Quire copy.'), [to, b] = app.folderField('A new, empty folder for the library');
  from.setAttribute('aria-label', 'The copy'); to.setAttribute('aria-label', 'A new, empty folder for the library');
  dialog('Open a library from a copy', [h('p', { class: 'hint' }, 'This makes a whole new library out of the copy. The library you have open now stays as it is, and so does the copy.'), a, b], {
    save: 'Make the library', onsave: () => {
      const dest = to.value.trim().replace(/^"|"$/g, '');
      return follow(`${url}/open`, { method: 'POST', json: { from: from.value, to: dest } }, ids => ids.length && dialog('Your library is ready', [
        h('p', {}, `It is in ${dest}. To use it, close Quire. Then press the Windows key and R together, paste this and press Enter:`),
        h('pre', { class: 'copies-command', tabindex: 0 }, `${start} --library "${dest}"`),
        h('p', { class: 'hint' }, 'Started the usual way, Quire opens the library you had before. The new one has no second copy yet, so choose a place for it.')], { cancel: 'Close' }));
    },
  });
}

function old(files) {
  const byTitle = Map.groupBy(files, f => f.title);
  dialog('Books you deleted long ago', [h('p', {}, 'These left your library more than 90 days ago and are still in the second copy. Removing them there can\u2019t be undone.'),
    h('ul', { class: 'copies-list' }, [...byTitle].map(([title, all]) => h('li', {}, title, h('span', { class: 'hint' }, ` ${size(all.reduce((n, f) => n + f.size, 0))}`))))], {
    save: 'Remove from the copy', cancel: 'Keep them', onsave: () => follow(`${url}/remove`, { method: 'POST', json: { files: files.map(f => f.file) } }),
  });
}

async function draw(content) {
  const s = await api(url);
  if (app.S.view !== 'copies') return;
  const restore = h('button', { onclick: () => open(s.start) }, 'Open a library from a copy');
  if (!s.chosen) {
    return content.replaceChildren(h('div', { class: 'empty' }, h('h2', {}, 'No second copy yet'),
      h('p', {}, 'Choose a USB stick or a cloud folder once. Quire keeps all your books, details and highlights there too, and checks every week that each book opens.'),
      h('div', { class: 'row-of' }, h('button', { class: 'primary', onclick: choose }, 'Choose a place'), restore)));
  }
  const stop = () => dialog('Stop keeping the second copy?', h('p', {}, `What is in ${s.path} stays there, but Quire no longer adds to it or checks it.`), { save: 'Stop keeping it', onsave: async () => { await api(url, { method: 'DELETE' }); draw(content).catch(fail); } });
  content.replaceChildren(h('div', { class: 'page copies' },
    h('header', {}, h('h2', {}, 'Second copy'), h('div', { class: 'row-of' }, h('button', { class: 'primary', disabled: s.busy || !s.here, onclick: () => run(`${url}/now`, { method: 'POST', json: {} }) }, 'Copy and check now'), h('button', { disabled: s.busy, onclick: choose }, 'Choose another place'))),
    h('p', { class: s.warn ? 'copies-line warn' : 'copies-line' }, s.warn && h('b', {}, 'Needs a look: '), s.line),
    h('p', { class: 'hint' }, [`${s.path}.`, s.done && `${plural(s.books, 'book')} and ${plural(s.notes, 'highlight or note', 'highlights and notes')}, ${s.size}. Last copied ${new Date(s.done).toLocaleString(undefined, { dateStyle: 'long', timeStyle: 'short' })}.`, s.busy && 'Quire is working on it now.'].filter(Boolean).join(' ')),
    s.kind === 'cloud' && h('p', { class: 'hint' }, 'Quire can\u2019t see whether your cloud service has finished uploading. Its own icon near the clock shows that.'),
    s.troubles.length > 0 && [h('h3', {}, 'What Quire found'), h('ul', { class: 'copies-list' }, s.troubles.map(t => h('li', {}, t)))],
    h('h3', {}, 'Using it without Quire'), h('p', {}, 'Open index.html in that folder. It lists every book with links to its files, and all your highlights and notes.'),
    s.old.length > 0 && [h('h3', {}, 'Books you deleted long ago'), h('p', {}, `${plural(new Set(s.old.map(f => f.title)).size, 'book')} you deleted from your library more than 90 days ago ${new Set(s.old.map(f => f.title)).size === 1 ? 'is' : 'are'} still in the copy.`), h('button', { disabled: s.busy || !s.here, onclick: () => old(s.old) }, 'Show them')],
    h('h3', {}, 'If you lose your library'), h('div', { class: 'row-of' }, restore, h('button', { onclick: stop }, 'Stop keeping this copy'))));
}

idea('copies', {
  nav: () => [{ label: 'Second copy', icon: 'copies', view: 'copies' }],
  views: { copies: { title: 'Second copy', draw } },
  banner: () => {
    const box = h('div', { class: 'copies-banner' });
    api(url).then(s => { if (s.warn) box.append(h('p', {}, s.line), h('button', { onclick: () => app.go('copies') }, 'Look at the second copy')); }).catch(() => {});
    return box;
  },
  setup: () => app.go('copies'),
});
