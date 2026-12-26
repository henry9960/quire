import { h, mac } from '../ui.js';
import { idea } from '../ideas.js';
import { folderArt } from '../folders.js';

// Most of these are only styles, in looks.css, under :root[data-on~="its key"].
idea('mouth', { drop: colour => folderArt(colour) });
// The search box moves to the sidebar.
const box = document.querySelector('#search');
document.querySelector('#side > header').after(box);
// The keys go down and away while the box is in use.
box.append(h('span', { class: 'keys', 'aria-hidden': 'true' }, h('kbd', {}, mac ? '\u2318' : 'Ctrl'), h('kbd', {}, 'K')));
box.hidden = false;
box.querySelector('input').placeholder = 'Search';
