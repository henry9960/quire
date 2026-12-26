# How Quire works

For anyone changing the code. What Quire does is in the [README](../README.md).

## The parts

Quire is a Flask server on `127.0.0.1` that only this computer can reach, shown in a WebView2 window. The page is plain
JavaScript modules, with no build step. The catalogue is SQLite.

| Where | What |
|---|---|
| `quire/__main__.py` | Starts Quire and opens the window |
| `quire/server.py` | The web API the page talks to |
| `quire/service.py` | What a person does with Quire, put together from the parts below |
| `quire/library.py` | The catalogue, categories, tags and trash, and a folder of ordinary files for each book |
| `quire/formats.py`, `epub.py`, `mobi_read.py` | Reading book files |
| `quire/convert.py`, `kf8.py`, `mobi6.py`, `build.py` | Converting. Everything becomes EPUB first, and EPUB becomes AZW3, or MOBI for Kindles from 2024 on |
| `quire/devices/` | Kindles and other readers. One thread does all the talking to them |
| `quire/sidecar.py`, `clippings.py` | Your place, highlights and notes, read from the Kindle |
| `quire/small.py`, `dressing.py` | Small books Quire writes itself, and what it adds to a book's first copy for the Kindle |
| `quire/sources.py` | Z-Library search results and the shared HTTP checks for article import |
| `quire/articles.py` | Turning a link into a book |
| `quire/mcp.py` | The server for assistants |
| `quire/mac.py`, `keychain.py` | The app, menus and passwords on a Mac. `Start Quire.command` starts it there |
| `quire/tools.py`, `programs.txt`, `setup_search.py` | Finding other programs, fetching missing ones, and setting up Find books |
| `quire/ideas/` | Reading aids, looks and other extras |
| `quire/static/` | The page: `app.js` the library, `folders.js` the category folders, `reader.js` the reader, `ui.js` shared pieces |

## Categories and tags

A tag has at most one category (`tag_home`). A category holds the books put in it and every book that has one of its tags. The
`filed` view joins the two, and each book counts once. Counts include the categories inside. Deleting a category moves its
tags and the categories inside it up a level.

When you open a folder, `travel()` in `folders.js` gives the same name to a cover in the folder and in the grid, and the
browser's View Transitions move one to the other. With reduced motion switched on in Windows, nothing moves.

## Adding an extra

1. Make a class in `quire/ideas/<key>.py` with a `key`, `label` and `what`. That makes it part of Quire.
   With `ready = False` it is only listed in Settings, under *Not ready yet*.
2. Fill in only the hooks it needs. They are listed in `quire/ideas/__init__.py`.
3. Put its part of the page in `quire/static/ideas/<key>.js` and `<key>.css`. The page's hooks are listed at the top of `quire/static/ideas.js`.
4. If it only changes how things look, add a class to `quire/ideas/looks.py` and style it in `looks.css` under `:root[data-on~=key]`.

## Book search

`Finder` in `quire/sources.py` has exactly one provider: `ZLibraryMCP` in `quire/zlibrary_source.py`.
The optional Node bridge initializes the pinned npm 1.4.0 server, discovers `search_books`, and
unwraps MCP structured or JSON text results. Version mismatch, HTML/browser checks, HTTP errors
and setup problems stay distinct. See [ZLIBRARY.md](ZLIBRARY.md) for setup and the investigation.

Only valid ratings from zero to five reach the UI; absent or invalid ratings are `null`.
`search-rating.js` renders accessible fractional stars. Downloads use private result handles,
a per-request temporary directory, and the existing import validation. Catalogue-add/remove
routes and other search providers are gone; old catalogue settings cannot enable them.
`Web` remains for article imports, with redirect, private-address and credential checks.

## Scanned PDFs

A scan is a photograph of a page with a hidden layer of text that a machine read. *PDFs that reflow* puts that text back in
order (`_scan.py`), then:

- parts words that were read as one ("ofthe") and mends those read as two ("man agers"). Windows' spell checker decides what is a
  word, on this computer. Only what isn't a word changes, and only into words that are;
- leaves this out for text that is short or not in English;
- keeps pages with tables, charts or unreadable text as pictures.

Some mistakes stay, mostly names and halves of broken words.

## Rules to keep

- Never lose a book, a highlight or a place. Files are written beside the old one and then swapped, and deleting goes to the trash.
- On the Kindle, change only files that Quire put there. Don't replace a book that is being read.
- Book text reaches the page as text, never as HTML.
- No removing DRM, and no sources that hand out books without the right to.
- Passwords go in Windows Credential Manager. Logs and messages show only the site part of an address.

## Tests

```
pip install -e .[dev]
pytest
```

They use made-up books, and never touch the internet or a plugged-in device. While trying things by hand, use a copy of your
library and `--no-usb`:

```
python -m quire --no-open --no-usb --port 8765 --library C:\temp\lib
```
