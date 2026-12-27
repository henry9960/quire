// Setting up Send to Kindle by email: three steps, with what somebody's own mail provider needs.
import { api, dialog, fail, field, h, icon, mac, toast } from './ui.js';

const app = (name, host, port, link, steps) => ({ name, host, port, link, steps });
const GOOGLE = app('Google', 'smtp.gmail.com', 465, 'https://myaccount.google.com/apppasswords', 'Type Quire as the name, press Create, and paste the 16 letters here. Google only offers this once 2-Step Verification is on.');
const APPLE = app('Apple', 'smtp.mail.me.com', 587, 'https://account.apple.com/account/manage', 'Under Sign-In and Security, open App-Specific Passwords. Make one called Quire and paste it here.');
const YAHOO = app('Yahoo', 'smtp.mail.yahoo.com', 465, 'https://login.yahoo.com/account/security', 'Under External connections, press Create app password. Name it Quire and paste it here.');
const AOL = app('AOL', 'smtp.aol.com', 465, 'https://login.aol.com/account/security', 'Make an app password there, name it Quire, and paste it here.');
const FASTMAIL = app('Fastmail', 'smtp.fastmail.com', 465, '', 'Make an app password in Fastmail\u2019s settings, name it Quire, and paste it here.');
const KNOWN = [[/^(gmail|googlemail)\.com$/, GOOGLE], [/^(icloud|me|mac)\.com$/, APPLE], [/^(yahoo\.[a-z.]+|ymail\.com|rocketmail\.com)$/, YAHOO], [/^aol\.com$/, AOL], [/^fastmail\.(com|fm)$/, FASTMAIL]];
const CLOSED = /^(outlook|hotmail|live|msn)\.[a-z.]+$/;  // Microsoft takes no passwords from other programs any more
// Somebody's Kindle is listed only on the Amazon they buy from.
const SHOPS = { GB: 'co.uk', IE: 'co.uk', DE: 'de', AT: 'de', FR: 'fr', ES: 'es', IT: 'it', NL: 'nl', CA: 'ca', AU: 'com.au', JP: 'co.jp', IN: 'in', BR: 'com.br', MX: 'com.mx' };
const shop = () => `amazon.${SHOPS[(navigator.language.split('-')[1] || '').toUpperCase()] || 'com'}`;

export async function mailDialog({ sent, back }) {
  let s, ready = false, was;
  try { s = await api('/api/settings'); } catch (e) { return fail(e); }
  const m = s.mail || {}, input = (value, more) => h('input', { value: value || '', autocomplete: 'off', spellcheck: 'false', ...more });
  const sender = input(m.sender, { type: 'email', placeholder: 'you@gmail.com' }), password = input('', { type: 'password', placeholder: s.has_password ? 'Saved. Leave empty to keep it' : 'Paste it here' }), kindle = input(m.kindle, { placeholder: 'name_123@kindle.com' });
  const host = input(m.host, { placeholder: 'smtp.example.com' }), port = input(m.port || 465, { inputmode: 'numeric' }), user = input(m.user !== m.sender && m.user, { placeholder: 'Same as your email' });
  const out = (href, text) => h('a', { class: 'out', href, target: '_blank', rel: 'noopener noreferrer' }, text, icon('next'));
  const how = h('div', { class: 'how' }), approve = h('div', { class: 'approve' }), server = h('details', {}, h('summary', {}, 'Mail server'), h('div', { class: 'pair w' }, field('Outgoing mail server', host), field('Port', port)), field('Sign-in name', user));
  const step = (n, title, ...kids) => h('li', {}, h('i', { 'aria-hidden': 'true' }, n), h('div', {}, h('h3', {}, title), kids));
  function adapt() {
    const mail = sender.value.trim(), at = mail.split('@')[1]?.toLowerCase() || '', it = KNOWN.find(([like]) => like.test(at))?.[1], closed = CLOSED.test(at);
    if (it && at !== was && !(m.sender === mail && m.host)) { host.value = it.host; port.value = it.port; }
    if (!it && KNOWN.some(([, k]) => k.host === host.value) && !(m.sender === mail && m.host)) { host.value = ''; port.value = 465; }
    if (/\.\w{2,}$/.test(at) && !it && !closed && at !== was) server.open = true;
    was = at;
    how.replaceChildren(...closed ? [h('p', { class: 'no' }, 'Outlook and Hotmail don\u2019t let other programs send email with a password. Use another address, such as Gmail. Or press Cancel and send with the cable or Amazon\u2019s page.')]
      : it ? [h('p', {}, `This is a separate password just for Quire. ${it.steps}`), it.link && out(it.link, `Open ${it.name}`)].filter(Boolean)
        : [h('p', {}, at ? 'Many providers want an app password, made in your account\u2019s security settings. Otherwise use your normal one.' : 'Not your normal password, but one made just for Quire. Fill in your email first, and Quire shows you where to get it.')]);
    password.parentElement.hidden = closed;
    approve.replaceChildren(h('p', {}, 'Then add ', mail.includes('@') ? h('b', {}, mail) : 'your email', ' to the Approved Personal Document E-mail List on the same page. Without this, Amazon throws the book away.'),
      ...mail.includes('@') ? [h('button', { type: 'button', class: 'out', onclick: () => navigator.clipboard.writeText(mail).then(() => toast('Address copied'), () => toast('It couldn\u2019t be copied')) }, 'Copy my address')] : []);
  }
  const el = dialog('Send to Kindle by email', h('div', { class: 'mailing' },
    h('p', { class: 'hint' }, 'Your Kindle has an email address of its own. Quire emails books to it, and they arrive over Wi-Fi. You set this up once.'),
    h('ol', {}, step(1, 'Your email', field('The address Quire sends from', sender)), step(2, 'An app password', how, field('App password', password, `Kept in ${mac ? 'your Mac\u2019s Keychain' : 'Windows Credential Manager'}.`)),
      step(3, 'Your Kindle', h('p', {}, 'On Amazon, open Preferences, then Personal Document Settings. Your Kindle\u2019s address is there.'), out(`https://www.${shop()}/hz/mycd/myx`, 'Open Amazon'), field('Your Kindle\u2019s address', kindle), approve)), server), {
    save: 'Connect', left: s.mail && h('button', { type: 'button', class: 'danger', onclick: async () => { try { await api('/api/settings/mail', { method: 'DELETE' }); el.close(); toast('Email settings removed'); } catch (e) { fail(e); } } }, 'Remove'),
    onsave: async () => { await api('/api/settings/mail', { method: 'PUT', json: { kindle: kindle.value, sender: sender.value, host: host.value, port: port.value, user: user.value, password: password.value } }); ready = true; toast('Your email is connected. Books take a few minutes to arrive. If Amazon emails you to confirm the first one, follow its link.', { sticky: true }); },
  });
  sender.addEventListener('input', adapt); adapt();
  el.addEventListener('close', () => { if (ready) sent?.(); else back?.(); });
}
