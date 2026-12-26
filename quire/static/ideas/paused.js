import { h } from '../ui.js';
import { addIcon, app, idea } from '../ideas.js';

addIcon('pause', '<circle cx="12" cy="12" r="8.500"/><path d="M10 9v6M14 9v6"/>');
idea('paused', {
  nav: () => {
    const n = app.S.facets?.status.paused || 0;
    return [{ lists: true, label: 'Not for now', icon: 'pause', n, current: app.S.view === 'library' && app.S.filters.some(f => f.field === 'status' && f.value === 'paused'), go: () => app.filter('status', 'paused') }];
  },
  detailActions: b => b.status === 'paused' ? h('button', { onclick: () => app.patch(b.id, { status: b.place ? 'reading' : '' }) }, 'Pick it up again')
    : b.status === 'reading' && h('button', { onclick: () => app.patch(b.id, { status: 'paused' }) }, 'Put down for now'),
});
