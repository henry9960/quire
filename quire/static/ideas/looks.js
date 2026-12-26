import { h } from '../ui.js';
import { idea } from '../ideas.js';
import { folderArt } from '../folders.js';

// Most of these are only styles, in looks.css, under :root[data-on~="its key"].
idea('mouth', { drop: colour => folderArt(colour) });
idea('sidesearch', {
  turned(on) {
    const box = document.querySelector('#search');
    if (on === (box.parentElement.id === 'side')) return;
    if (on) document.querySelector('#side > header').after(box); else document.querySelector('#where').after(box);
    box.querySelector('kbd')?.remove();
    if (on) box.append(h('kbd', {}, 'Ctrl K'));
    box.hidden = false;
    box.querySelector('input').placeholder = on ? 'Search' : 'Search title, author, tag';
  },
});
