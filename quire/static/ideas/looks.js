import { h } from '../ui.js';
import { idea } from '../ideas.js';
import { folderArt } from '../folders.js';

// Most of these are only styles, in looks.css, under :root[data-on~="its key"].
idea('mouth', { drop: colour => folderArt(colour) });
// The search box moves to the sidebar.
const box = document.querySelector('#search');
document.querySelector('#side > header').after(box);
box.append(h('kbd', {}, 'Ctrl K'));
box.hidden = false;
box.querySelector('input').placeholder = 'Search';
