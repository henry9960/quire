# Quire

A local ebook library for Windows, in the spirit of calibre: add books, tidy their details, read them,
convert them, and move them to and from a Kindle.

## Start

Double-click **Start Quire.cmd**. The first run needs [Python 3.11+](https://www.python.org/downloads/) and the
internet, and sets up its own environment in `%USERPROFILE%\.quire`. Your books go in `%USERPROFILE%\Quire Library`.

Options: `Start Quire.cmd --library D:\Books` keeps the library elsewhere. `--browser` uses your web browser; stop it
with *Quit Quire* in Settings or by closing the console window. `--no-usb` leaves plugged-in devices alone.

## From your computer to your Kindle in one step

Press **Upload and send**, at the bottom of the sidebar, and choose files. Or drag them onto the window and drop them on
**Add and send**. Quire adds them to the library, converts them if the Kindle needs it, and sends them. They go to the
Kindle that's plugged in, or to your Kindle's email address if you've set one up in Settings. With neither, Quire asks, and
sends by itself as soon as a Kindle is plugged in.

| Way | How | Sends |
|---|---|---|
| USB, older Kindles | Plug in. It shows up as a drive and appears at the left | AZW3, converted on the way |
| USB, 2024 models and Scribe | Plug in and **unlock**. Uses MTP | AZW3, converted on the way |
| Email | Set up once in Settings | EPUB or PDF, to about 36 MB or your mail provider's limit, often less |
| Amazon's page | *Send another way*, then *Open page* | EPUB or PDF, to 200 MB |

The first time a book goes over USB, Quire adds its chapter times (see *Good places to stop*), so a MOBI arrives as AZW3. A
book with nothing to add goes as the file you have. By email, a MOBI or AZW3 goes as an EPUB made from it, because Amazon's
email service no longer takes MOBI.

From a Kindle you can copy books into the library.
Kobo readers, memory cards and plain folders work too.

## Essays and articles from links

Copy a link and press **Ctrl+V** in the library, or paste up to 30 into *Add books*. Quire fetches each page, leaves out the
menus, adverts and comments, and makes a book with its title, author, date, description, headings, pictures and a cover.
It goes into the category you have open, or into *Essays*. A link straight to an EPUB or PDF adds that file.

Quire reads what the page gives to anyone. It doesn't sign in or get past a paywall, and pages that only show their words
through a program in the browser can't be read. Drawings in SVG are left out.

## Your place, highlights and notes

Whenever a Kindle is plugged in and unlocked, Quire saves your highlights, your notes and your place in each book it
knows. *Sync now* on the Kindle's page does it on request. What has been saved stays, even if you later clear it on the
Kindle. Your own books there aren't changed. The only files a sync adds or removes are small ones Quire writes itself, such
as a reminder from *The way back in*. Opening a book in Quire carries on from the Kindle's page. **Highlights** shows the
covers of the books that have any.

It needs the USB cable: books read only over Wi-Fi on another Kindle aren't seen.

## Categories, tags and filters

Categories are the folders at the top of *All books*. Press **New category** to make one, and open a folder to see what's
inside. Categories can go inside each other, have a colour, and take books dragged onto them. A book can be in several.
Deleting a category never deletes books.

Tags live inside categories. Drag a tag from the sidebar onto a category, or tick it in *Edit*, and every book with that tag shows
up there by itself. Tags without a category are under *Other tags*.

**Filter**, above your books, narrows them by reading status, format or rating.

| Key | Does |
|---|---|
| Ctrl K or / | Search |
| Ctrl A | Select every book |
| Ctrl V | Make books from copied links |
| Delete | Move the selected books to the trash |
| Esc | Clear the selection, or close a panel |

## Reading aids and other extras

These are part of Quire. Those marked with a star haven't been seen working on a real Kindle yet.

- **Books with edges:** covers show how long a book is, your place and your highlights.
- **Jackets:** a book without a cover gets one drawn from its own chapters.
- **Good places to stop\*:** the Kindle's contents say how long each chapter takes, and long chapters gain places to pause.
- **The way back in\*:** after two weeks away from a book, a two-page reminder appears on your Kindle.
- **PDFs that reflow\*:** *Make a reflowing copy*, in a PDF's details, makes a book whose text fits the Kindle's screen.
- **New Kindle, same page\*:** Quire keeps each book as it is on your Kindle, with your page, ready for a new one.
- **Teach it once:** correct an author, series, publisher or tag, and Quire offers to do the same to your other books.

Your reading speed, the days before a reminder, and corrections for new books are in Settings, under *Extras*. Chapter times and
notes go into a book only the first time it's sent, and only over USB, not by email. Quire never changes a book that is already on the Kindle by itself.

## Design options

*Design options*, at the bottom of the sidebar, has switches for how Quire looks and for *Who's this again?*, which puts notes on names into
books sent to your Kindle. *Sealed notes* and *Generate* are listed there too, but aren't ready to turn on. Everything is in [docs/OPTIONS.md](docs/OPTIONS.md).

## Missing details

When a book is added, Quire looks for details it lacks, such as a description or cover, on Open Library and Google
Books. It fills blanks only, and only when title and author match. This sends the title, author and ISBN to those two
sites. Turn it off in Settings.

## Find books

*Find books* searches **Z-Library only** through the pinned `zlibrary-mcp` 1.4.0 integration.
The full-width search bar accepts a title or author. Results show stars and a numeric rating out
of five when Z-Library supplies one; unrated books have no stars. This is the source's rating,
not your personal library rating. *Get* adds the book; *Get and send* also sends it to your Kindle.

See [Z-Library setup and diagnostics](docs/ZLIBRARY.md). The previous Gutenberg, Standard Ebooks,
OPDS and configurable HTML/JSON search providers and catalogue picker have been removed. Old
catalogue settings are ignored. Library metadata lookup and article import are separate features.

## Use it from an assistant

Quire's MCP server can search your library, use `find_books` to search Z-Library, add books and
send them to the Kindle. `list_sources` reports only Z-Library. Search results include an optional
`rating` out of five. It cannot change or delete your library books. *Sealed notes* isn't ready, so its two tools are refused.

```powershell
claude mcp add quire --scope user -- "$env:USERPROFILE\.quire\env\Scripts\python.exe" "C:\path\to\quire\quire_mcp.py"
```

## Search settings

`QUIRE_CUSTOM_SOURCES_FILE` can point to a JSON list containing the Z-Library MCP configuration;
by default Quire reads `quire_sources.json` in the app folder. Only its first Z-Library entry is
used. `${NAME}` placeholders read environment variables or the `.env` beside the JSON file.
`ZLIBRARY_EMAIL` and `ZLIBRARY_PASSWORD` are also accepted directly, with `ZLIB_EMAIL` and
`ZLIB_PASSWORD` supported for existing local setups. To set your login, copy `.env.example` to `.env` and fill in the
email and password. Git ignores `.env` but not `quire_sources.json`, so never type a login into that one.
`ZLIB_URL` is only a note of the website: Quire doesn't read it.
Restart Quire after changing settings. No credentials are sent in command-line arguments.

The shared HTTP transport used by article import still supports `QUIRE_TIMEOUT` (25 seconds),
`QUIRE_RETRIES` (1), `HTTPS_PROXY` and `HTTP_PROXY`. Z-Library requests use the MCP package's
transport and bounded timeouts; see the setup guide.

## Formats

| | Add | Read here | Convert from |
|---|---|---|---|
| EPUB, AZW3, MOBI, AZW, PRC, FB2, DOCX, HTML, TXT, CBZ | yes | yes | yes, to EPUB or AZW3 |
| PDF | yes | yes | with *Make a reflowing copy*, to one whose text fits the Kindle |
| KFX | yes | no | no |

## Limits

- Quire doesn't remove DRM. Most books bought from Amazon are locked: they can be stored, but not read or converted.
- Quire can't write MOBI or KFX files. AZW3 is Amazon's successor to MOBI and opens on every Kindle since 2011.
- A Kindle shows the contents list of a converted book as one flat list, in reading order.
- Covers on 2024 Kindles may show as grey in the Kindle's own library, because those models may hide the folder covers go in.
- Text from a scanned PDF keeps some reading mistakes, mostly in names and words broken across lines.
- Fixed-layout books (many picture books and manga) convert to normal flowing pages.
- Adding a calibre library brings its details, tags and covers, but not custom columns or a book's second language.
- Quire finds the Kindle's page by its words. If its own copy of the book has changed since it was sent, the place can be a little off.
- Highlights are matched to books by title and author. A subtitle that only one side has can stop a match.

## Links

The sidebar holds shortcuts to websites. *Edit* changes them. They are kept in `%USERPROFILE%\.quire\links.json`, not
with the app or the library.

## Where things are

Each book has a folder of ordinary files with a `metadata.opf`, so the library is readable without Quire.
Deleted books go to `.quire\trash` inside the library until you empty it. The log is `%USERPROFILE%\.quire\quire.log`.
The mail password is kept in Windows Credential Manager.

## More

- [What changed](CHANGELOG.md)
- [Every design option](docs/OPTIONS.md)
- [How Quire works, and how to change it](docs/HOW-IT-WORKS.md), with how to run the tests
- [Ideas](docs/IDEAS.md), ranked, with the reasons for what was left out
