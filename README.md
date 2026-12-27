# Quire

![Quire on Windows: categories as folders above a shelf of book covers, with a Kindle plugged in](docs/screenshot.webp)

A local ebook library for Windows and Mac, in the spirit of calibre: add books, tidy their details, read them,
convert them, and move them to and from a Kindle.

## Start

1. Download Quire. If it's a zip file, right-click it and choose *Extract All* first.
2. Double-click **Start Quire.cmd**. The first time, it fetches what it needs, which takes a minute or two and needs the internet.
3. To search for books, open **Find books** and add your Z-Library login. The first time, Quire gets its search ready by itself.

You don't have to install anything first. If Windows says it protected your PC, and you trust where your copy came from, choose
*More info*, then *Run anyway*. Your books go in `%USERPROFILE%\Quire Library`, and Quire's own files in `%USERPROFILE%\.quire`.
If the computer has no suitable Python (3.11 to 3.14), Quire keeps its own copy there.

Options: `Start Quire.cmd --library D:\Books` keeps the library elsewhere. `--browser` uses your web browser; stop it
with *Quit Quire* in Settings or by closing the console window. `--no-usb` leaves plugged-in devices alone.

### On a Mac

You need macOS 13 or newer and, for the first run, the internet. Quire fetches the rest by itself.

1. Put the `quire` folder in your home folder. If it's in Downloads, Documents or on the Desktop, macOS may ask
   whether Quire may look there.
2. Double-click **Start Quire.command**. A Terminal window sets Quire up and says when you can close it.
3. Quire opens in a window of its own. To start it without Terminal from then on, right-click its icon in the Dock and choose
   *Options*, *Keep in Dock*.

**If your Mac says it can't check the file.** macOS stops programs downloaded in a browser whose maker isn't
registered with Apple, and Quire's isn't. If you trust where your copy came from, allow this one file: double-click it once and close the message,
then open *System Settings*, *Privacy & Security*, scroll down to the line about *Start Quire.command* and press
*Open Anyway*. You do this once. There is no need to switch off any of your Mac's protection for other programs. A copy
fetched with `git clone` isn't stopped.

The same options work in Terminal: `"./Start Quire.command" --library ~/Books`. Quire's own files are in `~/.quire`, your books in
`~/Quire Library`. If you move the `quire` folder, double-click **Start Quire.command** once in its new place.

## From your computer to your Kindle in one step

Press **Add books**, then **Choose and send to Kindle**. Or drag them onto the window and drop them on
**Add and send**. Quire adds them to the library, converts them if the Kindle needs it, and sends them. They go to the
Kindle that's plugged in, or to your Kindle's email address if you've set one up in Settings. With neither, Quire asks, and
sends by itself as soon as a Kindle is plugged in.

| Way | How | Sends |
|---|---|---|
| USB, older Kindles | Plug in. It shows up as a drive and appears at the left | AZW3, converted on the way |
| USB, 2024 models and Scribe | Plug in and **unlock**. Uses MTP | MOBI, converted on the way |
| Email | Set up once in Settings | EPUB or PDF, to about 36 MB or your mail provider's limit, often less |
| Amazon's page | *Send another way*, then *Open page* | EPUB or PDF, to 200 MB |

The first time a book goes over USB, Quire adds its chapter times (see *Good places to stop*), so an older Kindle gets
a MOBI as AZW3. A book with nothing to add goes as the file you have. By email, a MOBI or AZW3 goes as an EPUB made from it, because Amazon's
email service no longer takes MOBI.

From a Kindle you can copy books into the library.
Kobo readers, memory cards and plain folders work too.

## Essays and articles from links

Copy a link and press **Ctrl+V** (**⌘V** on a Mac) in the library, or paste up to 30 into *Add books*. Quire fetches each page, leaves out the
menus, adverts and comments, and makes a book with its title, author, date, description, headings, pictures and a cover.
It goes into the category you have open, or into *Essays*. A link straight to an EPUB or PDF adds that file.

Quire reads what the page gives to anyone. It doesn't sign in or get past a paywall, and pages that only show their words
through a program in the browser can't be read. Drawings in SVG are left out.

## Your place, highlights and notes

Whenever a Kindle is plugged in and unlocked, Quire saves your highlights, your notes and your place in each book it
knows. *Sync now* on the Kindle's page does it on request. What has been saved stays, even if you later clear it on the
Kindle. Your own books there aren't changed. The only files a sync adds or removes are small ones Quire writes itself, such
as a reminder from *The way back in*. Opening a book in Quire carries on from the Kindle's page. **Highlights** shows the
covers of the books that have any. Click a highlight or note there to open the book in Quire at those words.

It needs the USB cable: books read only over Wi-Fi on another Kindle aren't seen.

## Categories, tags and filters

Categories are the folders at the top of *All books*. Press the **+** beside *Categories* in the sidebar to make one, and open a folder to see what's
inside. Categories can go inside each other, have a colour, and take books dragged onto them. A book can be in several.
Deleting a category never deletes books.

Tags live inside categories. Drag a tag from the sidebar onto a category, or tick it in *Edit*, and every book with that tag shows
up there by itself. Tags without a category are under *Other tags*.

**View**, above your books, sorts them, switches between covers and a list, and narrows them by reading status, format or rating.

| Windows | Mac | Does |
|---|---|---|
| Ctrl K or / | ⌘K or / | Search |
| Ctrl A | ⌘A | Select every book |
| Ctrl V | ⌘V | Make books from copied links |
| Delete | Delete | Move the selected books to the trash |
| Esc | Esc | Clear the selection, or close a panel |
| | ⌘, | Settings |

## Reading aids and other extras

These are part of Quire. Those marked with a star haven't been seen working on a real Kindle yet.

- **Books with edges:** covers show how long a book is, your place and your highlights.
- **Jackets:** a book without a cover gets one drawn from its own chapters.
- **Good places to stop\*:** the Kindle's contents say how long each chapter takes, and long chapters gain places to pause.
- **The way back in\*:** after two weeks away from a book, a two-page reminder appears on your Kindle.
- **PDFs that reflow\*:** *Make a reflowing copy*, in a PDF's details, makes a book whose text fits the Kindle's screen.
- **New Kindle, same page\*:** Quire keeps each book as it is on your Kindle, with your page, ready for a new one.
- **Who's this again?\*:** in a book on your Kindle, the name of someone who comes back after a long time opens the sentences that
  first introduced them.
- **Teach it once:** correct an author, series, publisher or tag, and Quire offers to do the same to your other books.

Your reading speed, the days before a reminder, and corrections for new books are in Settings, under *Extras*. Chapter times and
notes on names go into a book only the first time it's sent, and only over USB, not by email. Quire never changes a book that is already on the Kindle by itself.

*Sealed notes* and *Generate* are listed in Settings under *Not ready yet*. They do nothing so far.

## Missing details

When a book is added, Quire looks for details it lacks, such as a description or cover, on Open Library and Google
Books. It fills blanks only, and only when title and author match. This sends the title, author and ISBN to those two
sites. Turn it off in Settings.

## Find books

*Find books* searches **Z-Library only** through the pinned `zlibrary-mcp` 1.4.0 integration.
The search bar at the top accepts a title or author. Results show stars and a numeric rating out
of five when Z-Library supplies one; unrated books have no stars. This is the source's rating,
not your personal library rating. *Get* adds the book; *Get and send* also sends it to your Kindle.

The first time you open it, Quire installs its search program. That takes a few minutes and about 600 MB, and you can use the rest
of Quire meanwhile. Add your Z-Library login there or in Settings. The password is kept in Windows Credential Manager or your
Mac's Keychain, so it isn't in the `quire` folder if you pass that on. A login in a `.env` file is, so take that file out first.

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

On a Mac:

```sh
claude mcp add quire --scope user -- "$HOME/.quire/env/bin/python" "$HOME/quire/quire_mcp.py"
```

## Search settings

`QUIRE_CUSTOM_SOURCES_FILE` can point to a JSON list containing the Z-Library MCP configuration;
by default Quire reads `quire_sources.json` in the app folder. Only its first Z-Library entry is
used. `${NAME}` placeholders read environment variables or the `.env` beside the JSON file.
`ZLIBRARY_EMAIL` and `ZLIBRARY_PASSWORD` are also accepted directly, with `ZLIB_EMAIL` and
`ZLIB_PASSWORD` supported for existing local setups. A login typed into Quire comes before these. To use a file instead,
copy `.env.example` to `.env` and fill in the email and password. Git ignores `.env` but not `quire_sources.json`, so never type a login into that one.
`ZLIB_URL` is only a note of the website: Quire doesn't read it.
Restart Quire after changing settings. No credentials are sent in command-line arguments.

The shared HTTP transport used by article import still supports `QUIRE_TIMEOUT` (25 seconds),
`QUIRE_RETRIES` (1), `HTTPS_PROXY` and `HTTP_PROXY`. Z-Library requests use the MCP package's
transport and bounded timeouts; see the setup guide.

## Formats

| | Add | Read here | Convert from |
|---|---|---|---|
| EPUB, AZW3, MOBI, AZW, PRC, FB2, DOCX, HTML, TXT, CBZ | yes | yes | yes, to EPUB, AZW3 or MOBI |
| PDF | yes | yes | with *Make a reflowing copy*, to one whose text fits the Kindle |
| KFX | yes | no | no |

## Limits

- Quire doesn't remove DRM. Most books bought from Amazon are locked: they can be stored, but not read or converted.
- Quire can't write KFX files.
- Kindles from 2024 on get MOBI, because on a 2026 Kindle the AZW3 books that Quire made turned the screen white after about ten pages. MOBI has simpler pages: no fonts from the book, and only plain tables and margins. An AZW3 that is there already is replaced when you send the book again, and its page and highlights on the Kindle start afresh.
- A Kindle shows the contents list of a converted book as one flat list, in reading order.
- Kindles from 2024 on hide the folder that covers go in. Quire sends books to them as personal documents, so the Kindle shows the cover inside each book. It may list them under documents.
- Text from a scanned PDF keeps some reading mistakes, mostly in names and words broken across lines.
- Fixed-layout books (many picture books and manga) convert to normal flowing pages.
- Adding a calibre library brings its details, tags and covers, but not custom columns or a book's second language.
- Quire finds the Kindle's page by its words. If its own copy of the book has changed since it was sent, the place can be a little off.
- Highlights are matched to books by title and author. A subtitle that only one side has can stop a match.

## Where things are

Each book has a folder of ordinary files with a `metadata.opf`, so the library is readable without Quire.
Deleted books go to `.quire\trash` inside the library until you empty it. The log is `%USERPROFILE%\.quire\quire.log`,
or `~/.quire/quire.log` on a Mac, where Finder shows folders that start with a dot after ⌘⇧. (Command, Shift and full stop).
The mail password is kept in Windows Credential Manager, or in your Mac's Keychain.

## More

- [What changed](CHANGELOG.md)
- [How Quire works, and how to change it](docs/HOW-IT-WORKS.md), with how to run the tests
- [Ideas](docs/IDEAS.md), ranked, with the reasons for what was left out
