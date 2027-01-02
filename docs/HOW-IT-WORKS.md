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
| `quire/mend.py` | Putting damaged EPUBs back together, and tidying the copies that go to Amazon |
| `quire/convert.py`, `kf8.py`, `mobi6.py`, `build.py` | Converting. Everything becomes EPUB first, and EPUB becomes AZW3, or MOBI for Kindles from 2024 on |
| `quire/devices/` | Kindles and other readers. One thread does all the talking to them |
| `quire/sidecar.py`, `clippings.py` | Your place, highlights and notes, read from the Kindle |
| `quire/small.py`, `dressing.py` | Small books Quire writes itself, and what it adds to a book's first copy for the Kindle |
| `quire/sources.py` | Z-Library search results and the shared HTTP checks for article import |
| `quire/articles.py` | Turning a link into a book |
| `quire/mcp.py` | The server for assistants |
| `quire/mac.py`, `keychain.py` | The app, menus and passwords on a Mac. `Start Quire.command` starts it there |
| `quire/tools.py`, `programs.txt`, `setup_search.py` | Finding other programs, fetching missing ones, and setting up the search of Z-Library |
| `quire/online.py`, `themes.py` | Discover and missing details: Open Library, then Apple Books and Wikipedia. The themes books are sorted into |
| `quire/kept.py` | What Discover has found, kept on disk in `.quire/cache`, and what is fetched ahead |
| `quire/classics.py` | The books in the first-time guide. Setting Quire up fetches their covers into `~/.quire/welcome` |
| `quire/marks.py` | Highlights, notes and bookmarks made in the reader, the search inside a book, and looking words up |
| `quire/inside.py` | Searching inside the books of the library |
| `quire/webshelf.py` | The sites you follow, their posts, and pages kept with *Save to Quire* |
| `quire/postlist.py` | Finding the posts on a page that lists them, for sites without a feed |
| `quire/ideas/` | Reading aids, looks and other extras |
| `quire/static/` | The page: `app.js` the library, `explore.js` Discover, `reading.js` the reading list, `lists.js` your lists, `picker.js` choosing books for a list, `reorder.js` dragging lists into order, `webreads.js` and `postfronts.js` Following and its covers, `save.html` what *Save to Quire* opens, `inside.js` passages found in books, `reader.js` the reader, `welcome.js` the first-time guide, `mailing.js` setting up email, `folders.js`, `motion.js` and `symbols.js` the category folders, `moves.js` books moving from place to place, `rightclick.js` the menus, `closeup.js` the cover you can bend, `vitals.js` the row of figures, `themes.js` sorting into themes, `ui.js` shared pieces |

## Categories and tags

The page keeps categories and tags apart, but a category can fill itself by tag: a tag has at most one category (`tag_home`). A category holds the books put in it and every book that has one of its tags. The
`filed` view joins the two, and each book counts once. Counts include the categories inside. Deleting a category moves its
tags and the categories inside it up a level.

When you open a folder, `travel()` in `folders.js` gives the same name to a cover in the folder and in the grid, and the
browser's View Transitions move one to the other. With reduced motion switched on in Windows, nothing moves.

## Details from elsewhere

`Service.readers()` finds a library book in Open Library by title and author and keeps the answer in the `readers` table for 30 days, or 7 if there was
none. It never changes the book itself. `online.blurb()` is the backup for descriptions. A site that couldn't be reached isn't remembered as an
empty answer. Pictures from `/api/` are fetched with the `X-Quire` header, because a plain `<img>` can't send it.

A cover's address ends in `art`, the time its file changed. So other edits don't fetch it again.

## Syncing

A sync reads highlights, copies the books that are only on the Kindle (`Service._take_new`), and then reads the place in each book. The `met` setting
remembers which files were seen before, so a book that was deleted from the library isn't copied again. The `aboard` table holds which books are on which
device, as of the last look at it, and that is where *On your Kindle* comes from.

A Kobo has its own way, `Service._sync_kobo`, so that nothing about it can touch the Kindle's. `devices/kobo.py` copies `.kobo/KoboReader.sqlite` to a temporary
folder and reads highlights, notes and places there. It never writes to the Kobo's own database. Kobo doesn't document that database, so an update could change it.

## The reader

Each part of a book is a page in a sandboxed frame, laid out in columns as wide as the window, and turning a page scrolls by one of them. A place is the part and how
many letters and digits come before it, counted as in `sidecar.py`, so places, highlights and search results hold for any text size. Highlights are drawn with the
CSS Custom Highlight API and never change the book's own page. Those made in Quire are in `clippings` with the exact words in `placed`.

When the book scrolls, the parts stand under each other, each in a frame as tall as its text. `view.parts` has those that are laid out: the ones near the window are
fetched before they come into sight, and those far away are let go. `frame`, `at` and `view.nodes` belong to the part being read, so a place means the same in both.

## Adding an extra

1. Make a class in `quire/ideas/<key>.py` with a `key`, `label` and `what`. That makes it part of Quire.
   With `ready = False` it is only listed in Settings, under *Not ready yet*.
2. Fill in only the hooks it needs. They are listed in `quire/ideas/__init__.py`.
3. Put its part of the page in `quire/static/ideas/<key>.js` and `<key>.css`. The page's hooks are listed at the top of `quire/static/ideas.js`.
4. If it only changes how things look, add a class to `quire/ideas/looks.py` and style it in `looks.css` under `:root[data-on~=key]`.

## Book search

`Finder` in `quire/sources.py` has exactly one provider: `ZLibraryMCP` in `quire/zlibrary_source.py`.
The optional Node bridge initializes the pinned npm 1.4.0 server, discovers `search_books`, and
unwraps MCP structured or JSON text results. `integrations/zlibrary/session.py` keeps one signed-in session open for half an hour, so that a second search is quick; the bridge takes over if it can't. Version mismatch, HTML/browser checks, HTTP errors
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

## Releasing

The one-line install (`install.ps1`, `install.sh`) and the link in the README download `quire.zip` from the latest release, so every release needs one. Its files are in a
folder called `quire`:

```
git archive --format=zip --prefix=quire/ -o quire.zip v0.3.3
```

Both scripts come from the `main` branch. For trying them, `QUIRE_ZIP` is a zip file to use in place of the download, `QUIRE_DIR` where Quire goes, and with
`QUIRE_NO_START` nothing is opened.

## Rules to keep

- Never lose a book, a highlight or a place. Files are written beside the old one and then swapped, and deleting goes to the trash.
- In an AZW3, every piece of a chapter names an element in the page's shell, never one in another piece. `misplaced` in `mobi_read.py` checks it after each conversion.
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
