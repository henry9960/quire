# Quire

![Quire on Windows: categories as folders above a shelf of book covers, with a Kindle plugged in](docs/screenshot.webp)

A local ebook library for Windows and Mac, in the spirit of calibre: add books, tidy their details, read them,
convert them, and move them to and from a Kindle or Kobo.

| | |
|---|---|
| ![A book's own page, with its cover, rating, length and description](docs/book.webp) | ![Discover, with recommended books and their ratings](docs/discover.webp) |
| ![The reader with two pages and two highlights](docs/reader.webp) | ![The reading list, with Want to read, Blogs to read and Completed above two other lists](docs/reading-list.webp) |

## Start

On Windows, open **PowerShell** from the Start menu, paste this line and press Enter:

```powershell
irm https://raw.githubusercontent.com/henry9960/quire/main/install.ps1 | iex
```

On a Mac, open **Terminal**, paste this line and press Return:

```sh
curl -fsSL https://raw.githubusercontent.com/henry9960/quire/main/install.sh | bash
```

It downloads the [latest release](https://github.com/henry9960/quire/releases/latest) into a `quire` folder in your user folder, sets it up and opens it. The first time takes a
minute or two. You don't have to install anything else first. Paste the same line again to update: your books, logins and settings stay.

![The first step of the setup guide](docs/guide.webp)

A short guide then connects your Kindle or Kobo and Z-Library, helps you pick a few books, and sets how fast you read. You can skip any of it, and open it
again from Settings.

### Without the command

Download [quire.zip](https://github.com/henry9960/quire/releases/latest/download/quire.zip) and take it out of its zip file: on Windows, right-click it and choose *Extract All*.
Then double-click **Start Quire.cmd**, or on a Mac follow the steps below.

If Windows says it protected your PC, and you trust where your copy came from, choose
*More info*, then *Run anyway*. Your books go in `%USERPROFILE%\Quire Library`, and Quire's own files in `%USERPROFILE%\.quire`.
If the computer has no suitable Python (3.11 to 3.14), Quire keeps its own copy there.

Options: `Start Quire.cmd --library D:\Books` keeps the library elsewhere. `--browser` uses your web browser; stop it
with *Quit Quire* in Settings or by closing the console window. `--no-usb` leaves plugged-in devices alone.

### On a Mac

You need macOS 13 or newer and, for the first run, the internet. Quire fetches the rest by itself. If you used the line above, you are done.
With the zip file:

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
| USB, older Kindles | Plug in. It appears at the bottom left | AZW3, converted on the way |
| USB, 2024 models and Scribe | Plug in and **unlock**. It appears in the same place | MOBI, converted on the way |
| Email | Set up once in Settings | EPUB or PDF, to about 36 MB or your mail provider's limit, often less |
| Amazon's page | *Send another way*, then *Open page* | EPUB or PDF, to 200 MB |

If it doesn't appear, unlock it and leave its screen on, try another port on your computer, and try another cable, because some only charge. A Mac may also ask
whether the accessory can connect: choose *Allow*.

A book that is on your Kindle already says *On your Kindle*, as of the last time it was plugged in. To replace it with a newer copy, use *Send again* behind the
three dots. Books that went by email don't show until the Kindle is plugged in.

**By email.** Your Kindle has an email address of its own. Quire emails the book there from your account, and it arrives over Wi-Fi. *Set up* in Settings
takes you through it once: your email, an app password from Google, Apple or Yahoo, your Kindle's address, and adding your own address to Amazon's list
of approved senders. Outlook and Hotmail don't let other programs send email with a password. Books take a few minutes to arrive.

The first time a book goes over USB, Quire adds its chapter times (see *Good places to stop*), so an older Kindle gets
a MOBI as AZW3. A book with nothing to add goes as the file you have. By email, a MOBI or AZW3 goes as an EPUB made from it, because Amazon's
email service no longer takes MOBI.

Plug in a Kindle, and the books that are only on it are copied into your library by themselves. A book you deleted from Quire doesn't come
back, and nothing goes the other way until you press *Send*. Books bought from Amazon are mostly locked: they are listed, but can't be read here.
Turn this off in Settings.

A **Kobo** works the same way over USB: Quire sends it EPUBs, copies the books that are only on it, and saves your highlights, notes and place.
Books from Kobo's own shop are locked, so only their highlights come over. This was built with a made-up Kobo and hasn't been tried with a real one yet.
Memory cards and plain folders work too.

## Reading in Quire

Press *Read* on a book. Turn pages with the arrow keys, the mouse wheel, or a click at the edge of the page.

- **Aa** sets the page colour, text size, typeface, line spacing and width. The typefaces are those common in books that your computer has, such as
  Garamond and Baskerville. A book opens in its own typeface, and one you pick is kept for that book. Pages turn at once, or slide, fade or drift if you
  prefer. Next to *Aa*, switch between one page and two, or press *Scroll* to read the whole book as one long page.
- Select words to highlight them in four colours, write a note, copy them, look them up, or search the book for them.
- The panel at the left holds the contents with the time each chapter takes, your highlights and bookmarks, and a search of the whole book.
  Highlights from your Kindle or Kobo are in there too.
- A footnote opens where you are. Click a picture to see it large.
- At the end you can rate the book and go on to the next one on your list.

| Key | Does |
|---|---|
| ← → or Space | Turn the page |
| [ ] | The chapter before or after |
| T, H, Ctrl F (⌘F) | Contents, highlights, search |
| B, P, S | Bookmark the page, one page or two, scroll or turn pages |
| + − | Text size |

Your place carries over from the Kindle. Highlights you make in Quire stay in Quire. *Look it up* sends the word to Wiktionary and Wikipedia; everything else
stays on your computer.

## Following blogs and saving pages

![Following, with new posts from four made-up blogs](docs/following.webp)

**Following**, in the sidebar, brings you the new posts of the blogs, newsletters and magazines you choose. Press *Follow* and paste the address of any page of
the site, or of a writer's profile on Substack. Then keep the site's name or give it one of your own, which you can change later with *Rename*. If the site has no feed, Quire reads the posts from the page that lists them. *New* shows what you haven't opened from the past month, and *All* everything from the past year. Older posts are on the site's own page. Click a post to read it, press *Read later* to keep it
in *Blogs to read*, or send it to your Kindle. Quire looks for new posts while it is open.

**Save to Quire** is a button for your browser. Open *Blogs to read* in the reading list, press *Save from your browser*, and drag the button onto your
bookmarks bar. Press it on any page, and the page waits in *Blogs to read* with its reading time. Quire has to be open.

As with links, this gets what a page gives to anyone. It doesn't sign in or get past a paywall.

## Essays and articles from links

Copy a link and press **Ctrl+V** (**⌘V** on a Mac) in the library, or paste up to 30 into *Add books*. Quire fetches each page, leaves out the
menus, adverts and comments, and makes a book with its title, author, date, description, headings, pictures and a cover.
It goes into the category you have open, or into *Essays*. A link straight to an EPUB or PDF adds that file.

Quire reads what the page gives to anyone. It doesn't sign in or get past a paywall, and pages that only show their words
through a program in the browser can't be read. Drawings in SVG are left out.

## Your place, highlights and notes

Whenever a Kindle is plugged in and unlocked, Quire saves your highlights, your notes and your place in each book it
knows, and copies the books it doesn't have yet. *Sync now* on the Kindle's page does it on request. What has been saved stays, even if you later clear it on the
Kindle. Your own books there aren't changed. The only files a sync adds or removes are small ones Quire writes itself, such
as a reminder from *The way back in*. Opening a book in Quire carries on from the Kindle's page. **Highlights** shows the
covers of the books that have any. Click a highlight or note there to open the book in Quire at those words.

It needs the USB cable: books read only over Wi-Fi on another Kindle aren't seen.

## Categories, tags and filters

Categories are the folders at the top of *All books*. Press the **+** beside *Categories* in the sidebar to make one, and open a folder to see what's
inside. Categories can go inside each other, have a colour, and take books dragged onto them. A book can be in several.
Deleting a category never deletes books.

Tags say what a book is about. *Sort into themes*, under *Tags* in the sidebar, swaps the labels books come with for a short set of themes
such as Psychology, Product management and Sci-fi, after showing what each book would get. Tags have their own list in the sidebar, and the side panel shows and changes a book's tags. A
category can also fill itself: tick a tag under *Fill it by tag* in *Edit*, and every book with that tag goes in.

Right-click a book, several books or a folder for a menu of what you can do with it. Categories, lists and tags open beside the menu, so you can tick several.
*More by* shows what else the author wrote, in Discover or among your own books.

**View**, above your books, sorts them either way round, switches between covers and a list, and narrows them by reading status, time to read,
format or your rating. Pick several statuses or formats to see the books that have any of them.

Click a book for its panel, and its cover there for a page of its own: what readers gave it, its length, what it is about, your notes and
highlights, and more like it. Click the cover once more to pick it up, bend it or copy it.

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
- **The way back in\*:** a two-page reminder on your Kindle for a book you left weeks ago. Make one from the book's details, or turn on
  *Extras* > *The way back in* in Settings to get them by themselves.
- **PDFs that reflow\*:** *Make a reflowing copy*, in a PDF's details, makes a book whose text fits the Kindle's screen.
- **New Kindle, same page\*:** Quire keeps each book as it is on your Kindle, with your page, ready for a new one.
- **Who's this again?\*:** in a book on your Kindle, the name of someone who comes back after a long time opens the sentences that
  first introduced them.
- **Teach it once:** correct an author, series, publisher or tag, and Quire offers to do the same to your other books.

Your reading speed is in Settings: the time each book and chapter takes goes by it. The days before a reminder, and corrections for
new books, are there too, under *Extras*. Chapter times and
notes on names go into a book only the first time it's sent, and only over USB, not by email. Quire never changes a book that is already on the Kindle by itself.

*Sealed notes* is listed in Settings under *Not ready yet*. It does nothing so far.

## Reading list

*Reading list* shows what you are reading and how much is left, starting with the book you are furthest into, and your lists. Three of them are always there: *Want to read*, where every book you
add starts, *Blogs to read* and *Completed*. Open *Want to read* to see it by folder.

Press *New list* to make one of your own, and pick its books from your library or from *Discover*. Books from *Discover* go on the list when they have been downloaded. *Add books*, on
a list, adds more in the same way. You can also drag a book onto a list, or right-click it. A book can be on several lists.
Drag your lists into the order you like, or hold Alt and press an arrow key.

## Missing details

Quire looks for details your books lack, such as a description or cover, on Open Library and Google Books, by itself. It fills blanks
only, and only when title and author match. This sends the title, author and ISBN to those two sites. Books you had before keep their tags as they are.

## Discover

*Discover* starts with books you might like, by the themes of those you have, and what is popular this week. Search it by title, author
or topic, and results appear as you type. *View* narrows them by theme, length, age and rating. *See all* and the arrow beside a theme open every book in it,
and *Shuffle* shows three other kinds of books. Open one to see how it begins, what it is about, what readers gave it, which of
your own books it would stand beside, and more like it. Right-click works here as it does in your library.

It needs no login, key or account. Nearly all of it comes from Open Library. Where that has no description, Quire asks Apple Books and then
Wikipedia, and says so below the text. For the books in your library it looks up the same things.

Quire keeps what it has found on this computer, and fetches the likely next things in the background, so most pages are there at once. That also means
the titles and authors of your own books are looked up before you open them.

What is sent is the words you search for; for the recommendations up to four themes, such as *leadership*; and the titles and authors of the books you
look at and own.

*Get this book*, on one you like, finds a copy on **Z-Library** and shows the one that fits best, with the others below it. Once you have added your
login, Quire starts looking as soon as you stay with a book for a moment, so that the copy is there when you ask. *Get* adds
it to your library; *Get and send* also sends it to your Kindle. To search Z-Library yourself, use the button under the results. There,
books show Z-Library's own rating when it has one. All of this goes through the pinned `zlibrary-mcp` 1.4.0 integration.

The first time you search Z-Library, Quire installs its search program. That takes a few minutes and about 600 MB, and you can use the rest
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

- Quire's font is [Allo](https://github.com/joshpuckett/allo) by Josh Puckett, under the [SIL Open Font License](quire/static/fonts/Allo-OFL.txt). Quire's copy is made a little less round
- [What changed](CHANGELOG.md)
- [How Quire works, and how to change it](docs/HOW-IT-WORKS.md), with how to run the tests
- [Ideas](docs/IDEAS.md), ranked, with the reasons for what was left out
