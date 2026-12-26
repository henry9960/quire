import { api, dialog, fail, h } from '../ui.js';
import { app, idea } from '../ideas.js';

const others = 'Sending the same file again by cable may give the same blank page. Send it by email or through Amazon\u2019s page instead: then Amazon makes the Kindle\u2019s file itself. Remove the blank copy from your Kindle first, so that you don\u2019t end up with two.';
async function answer(id, title, fine) {
  try { await api(`/api/ideas/opened/${id}`, { method: 'POST', json: { fine } }); } catch (e) { return fail(e); }
  app.reload({ keep: true }).catch(fail);
  if (!fine) dialog('Send it another way', [h('p', {}, `Quire won\u2019t count ${title} as read.`), h('p', {}, others)], { cancel: 'Not now', save: 'Choose how to send it', onsave: () => { app.sendWireless([id]); } });
}
const ask = b => h('div', { class: 'opened', role: 'group', 'aria-label': `Did ${b.title} open properly?` },
  h('div', {}, h('b', {}, `Did ${b.title} open properly?`), h('p', { class: 'hint' }, 'Your Kindle said it was finished minutes after you sent it. Some Kindles show certain books as one blank page.')),
  h('div', { class: 'row-of' }, h('button', { onclick: () => answer(b.id, b.title, true) }, 'Yes, it\u2019s fine'), h('button', { onclick: () => answer(b.id, b.title, false) }, 'No, it was blank')));

idea('opened', {
  banner: () => {
    const box = h('div', { class: 'openeds' });
    api('/api/ideas/opened').then(({ books }) => box.replaceChildren(...books.slice(0, 3).map(ask))).catch(() => {});
    return box;
  },
  detail: b => b.x?.opened && (b.x.opened.state === 'asked' ? ask(b) : h('div', { class: 'opened' }, h('b', {}, 'It opened as a blank page on your Kindle'), h('p', { class: 'hint' }, others),
    h('div', { class: 'row-of' }, h('button', { onclick: () => app.sendWireless([b.id]) }, 'Send another way'), h('button', { onclick: () => answer(b.id, b.title, true) }, 'It opens now')))),
});
