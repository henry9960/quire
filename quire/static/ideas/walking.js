import { api, dialog, fail, field, h, icon, size, toast } from '../ui.js';
import { addIcon, app, idea } from '../ideas.js';

addIcon('listen', '<path d="M4 14v-2a8 8 0 0 1 16 0v2"/><rect x="3" y="14" width="4.500" height="6" rx="1.500"/><rect x="16.500" y="14" width="4.500" height="6" rx="1.500"/>');
const base = '/api/ideas/walking', seen = new Map();
const lasts = s => s < 90 ? `${Math.round(s)} s` : `${Math.round(s / 60)} min`;
// The page may only ask for things with Quire's own header, so sound is fetched first and played from memory.
const sound = async (path, more) => {
  const r = await fetch(`${base}${path}`, { headers: { 'X-Quire': '1', ...(more && { 'Content-Type': 'application/json' }) }, ...more });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'That recording couldn\u2019t be opened.');
  return URL.createObjectURL(await r.blob());
};

// The player sits under everything else, so it carries on while the person looks around.
let bar = null;
// The rows on screen were drawn before the listening began, so they have to be told where it stopped.
const told = (id, at) => { for (const v of seen.values()) for (const r of v.recordings) if (r.id === id) r.stopped = at; };
function shut() {
  if (!bar) return;
  const { el, audio, url, r } = bar;
  audio.pause();
  if (audio.currentTime > 1) {
    const at = r.stopped = audio.ended ? 0 : audio.currentTime;
    told(r.id, at);
    api(`${base}/audio/${r.id}/stopped`, { method: 'POST', json: { at } }).catch(() => {});
  }
  URL.revokeObjectURL(url); el.remove(); bar = null;
}
addEventListener('pagehide', () => {  // Quire's window was closed
  if (bar?.audio.currentTime > 1 && !bar.audio.ended) fetch(`${base}/audio/${bar.r.id}/stopped`, { method: 'POST', keepalive: true, headers: { 'X-Quire': '1', 'Content-Type': 'application/json' }, body: JSON.stringify({ at: bar.audio.currentTime }) }).catch(() => {});
});
async function play(r, title) {
  let url;
  try { url = await sound(`/audio/${r.id}`); } catch (e) { return fail(e); }
  const same = bar?.r.id === r.id && bar.r;
  shut();
  if (same) r.stopped = same.stopped;
  const audio = h('audio', { controls: true, src: url, 'aria-label': title });
  audio.addEventListener('loadedmetadata', () => { if (r.stopped && r.stopped < audio.duration - 5) audio.currentTime = r.stopped; }, { once: true });
  const el = h('section', { class: 'walking-bar', 'aria-label': 'Audio' }, h('div', {}, h('b', {}, title), h('small', {}, r.about)), audio,
    h('button', { onclick: () => stopped(r, audio) }, 'I stopped here'),
    h('button', { class: 'icon', 'aria-label': 'Close the player', onclick: shut }, icon('close')));
  document.querySelector('#main').append(el);
  bar = { el, audio, url, r };
  audio.play().catch(() => {});
}
async function stopped(r, audio) {
  audio.pause();
  try {
    const at = r.stopped = audio.currentTime;
    told(r.id, at);
    const s = await api(`${base}/audio/${r.id}/stopped`, { method: 'POST', json: { at } });
    dialog('You stopped here', [h('p', { class: 'quote' }, s.sentence),
      h('p', {}, s.percent === null ? 'The book\u2019s file has changed since this was made, so Quire can\u2019t say how far in that is.' : `That\u2019s about ${Math.round(s.percent)}% into the book${s.chapter ? `, in ${s.chapter}` : ''}.`),
      h('p', { class: 'hint' }, 'Quire can\u2019t move your place on the Kindle. To get there, open the book on the Kindle, tap the top of the page, choose Search and type a few words of this sentence.')], { cancel: 'Close' });
  } catch (e) { fail(e); }
}

function save(r) {
  const [input, el] = app.folderField('Folder', 'Pick a folder that your phone can reach, such as OneDrive, or the phone itself if it shows up as a drive.');
  input.setAttribute('aria-label', 'Folder');
  dialog('Save the audio', el, { save: 'Save here', onsave: async () => { const { name } = await api(`${base}/audio/${r.id}/save`, { method: 'POST', json: { folder: input.value } }); toast(`Saved as ${name}`); } });
}

function part(b) {
  const box = h('div', { class: 'walking' });
  const load = async () => { try { const v = await api(`${base}/${b.id}`); seen.set(b.id, v); draw(v); } catch { /* the book is gone */ } };
  function draw({ plan, recordings }) {
    const make = async e => {
      e.currentTarget.disabled = true;
      try {
        const { job } = await api(`${base}/${b.id}/make`, { method: 'POST', json: {} });
        app.after.set(job.id, async made => {
          const v = await api(`${base}/${b.id}`).catch(() => null);
          if (!v) return;
          seen.set(b.id, v);
          if (box.isConnected) draw(v); else if (app.S.detail === b.id) app.openDetail(b.id).catch(fail);
          if (made.length && v.recordings[0]) toast(`${b.title} is ready to listen to`, { action: 'Play', run: () => play(v.recordings[0], b.title) });
        });
        app.track(job);
      } catch (x) { fail(x); draw({ plan, recordings }); }
    };
    box.replaceChildren(...[
      plan.missing && h('p', { class: 'hint' }, `To listen to this book, add a ${plan.missing} voice to Windows: open Settings, then Time & language, then Speech, and choose Add voices.`),
      plan.minutes && h('button', { onclick: make }, icon('listen'), `Listen from ${b.kindle?.percent != null ? 'here' : 'the start'} (about ${plan.minutes} min)`),
      plan.minutes && h('p', { class: 'hint' }, `${plan.about}. Made on this computer.`),
      ...recordings.map(r => h('div', { class: 'walking-row' }, h('div', {}, r.about, h('small', {}, [new Date(r.made).toLocaleDateString(undefined, { day: 'numeric', month: 'long' }), lasts(r.seconds), size(r.size)].join(', '))),
        h('div', { class: 'row-of' }, h('button', { onclick: () => play(r, b.title) }, r.stopped ? 'Carry on' : 'Play'), h('button', { onclick: () => save(r) }, 'Save to a folder'),
          h('button', { class: 'plain', onclick: async () => { try { if (bar?.r.id === r.id) shut(); await api(`${base}/audio/${r.id}`, { method: 'DELETE' }); load(); } catch (e) { fail(e); } } }, 'Delete')))),
    ].filter(Boolean));
  }
  if (seen.has(b.id)) draw(seen.get(b.id));
  load();
  return box;
}

async function setup() {
  let s;
  try { s = await api(`${base}/setup`); } catch (e) { return fail(e); }
  const add = h('p', { class: 'hint' }, 'To add a voice, open Windows Settings, then Time & language, then Speech, and choose Add voices.');
  if (!s.languages.length) return dialog('Carry on walking', [h('p', {}, 'There are no voices on this computer yet.'), add], { cancel: 'Close' });
  const speed = h('select', {}, s.speeds.map(([v, t]) => h('option', { value: v, selected: v === s.speed }, t)));
  const picks = s.languages.map(l => [l, h('select', {}, l.voices.map(v => h('option', { value: v.id, selected: v.id === l.chosen }, `${v.name} (${v.country})`)))]);
  const hear = async pick => { try { const url = await sound('/sample', { method: 'POST', body: JSON.stringify({ voices: { it: pick.value }, speed: +speed.value }) }), a = new Audio(url); a.addEventListener('ended', () => URL.revokeObjectURL(url)); await a.play(); } catch (e) { fail(e); } };
  dialog('Carry on walking', [
    h('p', { class: 'hint' }, 'Quire reads with the voices Windows has on this computer. Nothing goes online.'),
    ...picks.map(([l, pick]) => h('div', { class: 'walking-voice' }, field(`Voice for books in ${l.name}`, pick), h('button', { type: 'button', 'aria-label': `Hear the voice for ${l.name}`, onclick: () => hear(pick) }, 'Hear it'))),
    field('Speed', speed), add, h('p', { class: 'hint' }, 'Quire keeps the last 5 recordings.'),
  ], { onsave: () => api(`${base}/setup`, { method: 'PUT', json: { voices: Object.fromEntries(picks.map(([l, p]) => [l.code, p.value])), speed: +speed.value } }).then(() => { if (app.S.detail) app.openDetail(app.S.detail).catch(fail); }) });
}

idea('walking', { detail: part, setup });
