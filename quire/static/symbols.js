// The symbols on the front of folders. A folder has the one that was picked for it, or else the first that suits its name.
import { drawing } from './folders.js';

// key: [what it is called, the names it suits, the drawing, 64 by 64]. The last suits every name.
export const SYMBOLS = {
  sparkle: ['Sparkle', /\ba\.?i\b|robot|machine|tech|comput|cod(e|ing)/i, 'M32 6 38 25 57 32 38 39 32 58 26 39 7 32 26 25ZM54 5l2.500 7.500L64 15l-7.500 2.500L54 25l-2.500-7.500L44 15l7.500-2.500Z'],
  moon: ['Moon', /fiction|novel|stor(y|ies)|fantasy/i, 'M42 6A27 27 0 1 0 58 42 22 22 0 0 1 42 6ZM54 8l2 6 6 2-6 2-2 6-2-6-6-2 6-2Z'],
  leaf: ['Leaf', /life|self|health|mind|nature/i, 'M12 52C6 24 26 8 58 8 60 40 42 58 20 52L36 30 14 58 8 56Z'],
  speech: ['Speech bubble', /communic|talk|speak|language/i, 'M12 10H52a8 8 0 0 1 8 8V38a8 8 0 0 1-8 8H32L18 58V46H12a8 8 0 0 1-8-8V18a8 8 0 0 1 8-8Z'],
  people: ['People', /people|manag|lead|team|sociolog|psych/i, 'M23 30a11 11 0 1 0 0-22 11 11 0 0 0 0 22ZM45 32a9 9 0 1 0 0-18 9 9 0 0 0 0 18ZM4 56c0-13 8-21 19-21s19 8 19 21ZM46 56h15c0-11-6-19-16-19-1.500 0-3 .2-4.400.6C44.200 42 46 48.500 46 56Z'],
  briefcase: ['Briefcase', /work|career|job|business/i, 'M22 16v-4a6 6 0 0 1 6-6h8a6 6 0 0 1 6 6v4h12a6 6 0 0 1 6 6v9H4v-9a6 6 0 0 1 6-6ZM28 16h8v-4h-8ZM4 36h22v5h12v-5h22v14a6 6 0 0 1-6 6H10a6 6 0 0 1-6-6Z'],
  box: ['Box', /product|design|startup|market/i, 'M32 4 58 17 32 30 6 17ZM4 23 29 35.500V61L4 48ZM60 23 35 35.500V61L60 48Z'],
  flask: ['Flask', /scien|physic|chem|bio|math/i, 'M24 6h16v5h-3v13l18 27a6 6 0 0 1-5 9H14a6 6 0 0 1-5-9l18-27V11h-3Z'],
  coin: ['Money', /money|financ|invest|econom/i, 'M32 4A28 28 0 1 0 32.010 4ZM29 14H35V18C40 19 43 22 43 26H37C37 24 35 23 32 23S27 24 27 26 29 29 33 30C40 31 44 34 44 39S40 46 35 47V51H29V47C23 46 20 43 20 38H26C26 41 28 42 32 42S38 41 38 39 36 36 31 35C24 34 21 31 21 26S24 19 29 18Z'],
  bulb: ['Light bulb', /idea|creativ|think|learn/i, 'M32 4A20 20 0 0 0 20 40C23 42 24 45 24 48H40C40 45 41 42 44 40A20 20 0 0 0 32 4ZM25 51H39V55H25ZM28 58H36V61H28Z'],
  plane: ['Paper plane', /travel|holiday|abroad/i, 'M4 30 60 6 44 58 30 40 48 18 22 36Z'],
  columns: ['Columns', /histor|politic|philosoph|classic/i, 'M32 4 60 18V23H4V18ZM10 27H18V48H10ZM28 27H36V48H28ZM46 27H54V48H46ZM4 52H60V59H4Z'],
  palette: ['Palette', /\barts?\b|paint|photo/i, 'M32 6C16 6 4 17 4 32S16 58 30 58C36 58 36 52 34 49 32 45 35 41 40 41H48C55 41 60 36 60 29 60 15 47 6 32 6ZM18 24a4 4 0 1 0 .01 0ZM30 15a4 4 0 1 0 .01 0ZM44 20a4 4 0 1 0 .01 0ZM16 36a4 4 0 1 0 .01 0Z'],
  note: ['Music', /music/i, 'M22 10 56 4V44A8 8 0 1 1 50 36.500V18L28 22V50A8 8 0 1 1 22 42.500Z'],
  cup: ['Cup', /food|cook|recipe|coffee/i, 'M10 18H46V22H50A10 10 0 0 1 50 42H45A16 16 0 0 1 30 52H26A16 16 0 0 1 10 36ZM46 28V36H50A4 4 0 0 0 50 28ZM8 56H48V60H8Z'],
  dumbbell: ['Dumbbell', /sport|fitness|gym|running/i, 'M12 18H20V46H12ZM44 18H52V46H44ZM20 28H44V36H20ZM4 24H10V40H4ZM54 24H60V40H54Z'],
  glass: ['Magnifying glass', /myster|crime|detective|thriller/i, 'M27 6A21 21 0 1 0 39.500 43.900L53 57.500 58 52.500 44.500 39A21 21 0 0 0 27 6ZM27 13A14 14 0 1 1 26.990 13Z'],
  house: ['House', /home|house|family|parent|kids/i, 'M32 6 60 30H52V56H38V40H26V56H12V30H4Z'],
  heart: ['Heart', /love|romance|relationship/i, 'M32 57C10 42 4 32 4 22A14 14 0 0 1 32 16 14 14 0 0 1 60 22C60 32 54 42 32 57Z'],
  star: ['Star', /favou?rite|\bbest\b/i, 'M32 5 40 23.500 60 25.500 45 39 49.500 59 32 48.500 14.500 59 19 39 4 25.500 24 23.500Z'],
  book: ['Book', /./, 'M4 12c10-4 19-3 26 2v42c-7-5-16-6-26-2ZM60 12c-10-4-19-3-26 2v42c7-5 16-6 26-2Z'],
};
export const symbolFor = name => Object.keys(SYMBOLS).find(k => SYMBOLS[k][1].test(name)) || 'book';  // no name matches nothing
export const symbol = key => drawing('0 0 64 64', [(SYMBOLS[key] || SYMBOLS.book)[2], '']);
