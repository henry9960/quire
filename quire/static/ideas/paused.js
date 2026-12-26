import { h } from '../ui.js';
import { app, idea } from '../ideas.js';

idea('paused', {
  detailActions: b => b.status === 'paused' ? h('button', { onclick: () => app.patch(b.id, { status: b.place ? 'reading' : '' }) }, 'Pick it up again')
    : b.status === 'reading' && h('button', { onclick: () => app.patch(b.id, { status: 'paused' }) }, 'Put down for now'),
});
