# Changes

## 0.3.4

- Discover shows its recommendations again after the first day. Filtered searches and some book descriptions that were a few weeks old could fail in the same way.

## 0.3.3

- Books that Quire made for Kindles from before 2024 could stop turning pages, skip some, or close with an error that asks you to download them again. Parts of a chapter pointed at places that the Kindle hadn't loaded yet. Press *Send again* for the books that are on your Kindle already; your place or a highlight in them may move by a few words.
- Very large pictures, and pictures made for print, are made smaller or changed to screen colours on the way to a Kindle.
- Damaged EPUBs are put back together as far as they can be: downloads that were cut short, files with a broken list of chapters, and books with a spoiled chapter or picture. Quire says so when some of the text may be missing.
- Mistakes inside a book no longer swallow the text after them, such as a table, list or stylesheet that was never closed.
- Books that go to Amazon by email, or through the folder for Amazon's app, are tidied first. Broken pages, missing pictures and wrong entries in a book's list of files are put right in the copy that is sent. The book in your library stays as it is.
- A book without a table of contents gets one from its headings.

## 0.3.2

- A site you follow can have a name of your own. Quire asks when you follow it, and *Rename* is beside its address, or in the menu when you right-click its name.
- *Follow* takes the address of a writer's profile on Substack and finds their newsletter. It used to follow Substack's front page.

## 0.3.1

- The reader can scroll. Press *Scroll* at the top, or S, and the whole book is one long page, with each chapter running on into the next. Your place, highlights, bookmarks, search and contents work as they do with pages, which stay the way books open until you change it.
- Going back to a chapter you had already read could show an empty page. It no longer does.
- *Following* also takes sites that have no feed. Quire reads the posts from the page that lists them.
- A post without a picture gets the site's own icon on its cover.
- In the reading list, *Want to read*, *Blogs to read* and *Completed* have a row to themselves, above your own lists.

## 0.3.0

- Searching the library also searches inside your books. The passages show under the books that match, with the words marked, and open in the reader at that place. Put words in quotation marks to find them in a row.
- Quire no longer puts reminders called *The way back into…* on your Kindle unless you ask. Turn them on under *Extras* in Settings, or make one from a book's details. You can delete the ones that are there.
- The reading list has *Want to read*, *Blogs to read* and *Completed* as lists that are always there, beside your own. *Reading now* is one row that you scroll or drag to the side, and starts with the book you are furthest into. Inside *Want to read* are your folders.
- Drag your lists into the order you like. With the keyboard, hold Alt and press an arrow key.
- A new list asks which books go on it. *Add books* on a list picks them from your library or Discover, and those from Discover go on the list once they are downloaded.
- *Following*, in the sidebar, shows new posts from the blogs, newsletters and magazines you follow. Read them, keep them for later, or send them to your Kindle like a book.
- *Save to Quire* is a button for your browser's bookmarks bar. It keeps the page you are on in *Blogs to read*.
- Books move: they slide to their new places when you sort, search or filter, and come together when you drag several into a folder. A book you finish gets a green ribbon, or goes over to *Completed* in the reading list. *Shuffle* in Discover turns the covers over. With reduced motion on in Windows or macOS, they stay still.
- A blue dot marks a book that is new in your library, until you open it or a month has passed.
- A book you get from *Discover* keeps the cover it had there.
- *New category* opens again. In 0.2.0 and 0.2.1 nothing happened when you pressed it.
- In Discover, long titles under *other copies* stay inside their box.
- Quire keeps the same address on your computer from one start to the next.

## 0.2.1

- *More by* in the right-click menu opens everything the author wrote in Discover. If you have more of their books, it opens to the side, and you choose between those and Discover.
- On a Mac, a Kindle that shows up as a disk is recognised by its name, also when its system folder is hidden or macOS is slow to describe the disk.
- Also on a Mac, when a Kindle or Kobo is plugged in and Quire can't use it, Quire says why: macOS isn't letting it look at the disk, or the disk hasn't opened.
- If nothing appears after a few seconds, the setup guide shows what to try, such as another port or cable.
- Quitting while Quire looked things up in the background could end in a crash message. It no longer does.
- The search box no longer shows at the top right for a moment when the page loads.
- On Windows, a book with a very long title could fail to download. Quire now saves it under a short name first.
- When your network blocks Z-Library's usual address, Quire tries six others. The first search also starts several seconds sooner.
- Quire says so when Z-Library refuses your login, can't be reached, or has no download for a copy. Before, all of these could give the same unclear message.

## 0.2.0

### Reading
- A new reader. It opens in one page or two, with typefaces common in books, four page colours, and settings for size, spacing and width.
- Highlight in four colours, write notes, bookmark pages, look words up, and search the whole book.
- The contents show how long each chapter takes, and the page says how much is left in it.
- Footnotes open where you are, pictures open large, and the end of a book offers the next one on your list.
- Highlights from your Kindle or Kobo show on the page.
- A note shows under the words it was written on, in one piece, in Highlights, on a book's page and in the exported file.

### Starting
- Install or update with one line in PowerShell or Terminal.
- A short guide the first time: connect an e-reader and Z-Library, pick a few books, and time your reading. Skip any of it, or open it again from Settings.

### Discover
- Quire keeps what it has found and fetches ahead, so pages, covers and descriptions are mostly there at once. Your own books show theirs without waiting.
- Results appear as you type, and *View* filters by theme, length, age and rating.
- An arrow beside a theme opens every book in it.
- Books without a page count show an estimate, marked with ~.
- Discover sits below *All books* in the sidebar.

### Your library
- A new font, Allo.
- A book that is on your Kindle or Kobo already says so, in place of *Send to Kindle*. *Send again* is behind the three dots.
- Categories, lists and tags open beside the right-click menu, which stays open while you tick them.
- Setting up Send to Kindle by email goes step by step, with links to the right pages of Google, Apple, Yahoo and Amazon.
- Missing details always fill in by themselves, also for books that were added without the internet. There is no setting for it any more.
- Each page's name has a count beside it, and everything lines up on the same edge.
- Your lists are lit by the colours of their books.
- Every book starts as *Want to read*. The reading list goes: reading now, your lists, want to read, completed.
- Covers lift when you point at them. A long description folds away when you close the book, or with *Hide*.

### Kobo
- A Kobo now does what a Kindle does over USB: books, highlights, notes and your place. This hasn't been tried with a real one yet.

## 26 December 2026

### Starting
- Nothing has to be installed first. If a computer has no suitable Python, *Start Quire* fetches one for itself.
- The search of Z-Library sets itself up the first time you want a book, with everything it needs.
- Type your Z-Library login when Quire asks, or in Settings. A `.env` file still works, but isn't needed.
- Empty pages are centred. Without a Kindle, the sidebar shows one with its cable.

### Your library
- Click a highlight or note to open the book in Quire at those words. Your place in the book stays where it was until you turn a page.
- Highlights show their page. When the Kindle gave only a location, it is about where the page would be in print.
- A book that Apple Books keeps as a folder is no longer added twice.
- A selected book lifts a little and a blue ribbon drops into it.
- A book's details open in a side panel that slides in from the right edge, lit by the colours of its cover. Status, length and categories are a tidy list.
- Each book has a place for your own notes in its side panel. They save as you type, stay on this computer, and go to the trash and back with the book. An assistant connected to Quire isn't shown them.
- The side panel has no close button. Click beside it or press Esc.
- Click the cover in the side panel for the book's own page: a large cover, the whole description, your notes and your highlights.
- Folders carry their name and a symbol on the front, float open in a soft light, and their books fly out to the page and back in again when you leave.
- Quire signs in to Z-Library once and keeps that open for a while, and looks for a copy as soon as you stay with a book, so *Get this book* answers much sooner.
- Discover shows its first results in about half the time, and loads what the books are about before you open one.
- Books in your library show the same as those in Discover: what readers gave them, how long they are, how they begin, what they are about, and a row of more like them to drag through.
- A description that Open Library doesn't have comes from Apple Books or Wikipedia.
- Click the cover on a book's own page to pick it up. Turn it, bend it, or copy it.
- **View** is new inside: sort by length or last use, turn the order around, filter by time to read, and pick several statuses or formats at once.
- Categories, tags and lists each have a line of their own. Long ones run off to the side: drag them.
- Rating a book shows at once, without the page flashing.
- Tags in the sidebar start folded away.
- Yellow folders are a warmer yellow with white names.
- *Shuffle* in Discover shows three other kinds of books each time you press it.
- *Write a note* opens the book at the side, ready to type.
- Pick a folder's symbol where you pick its colour. Until you do, it goes by the folder's name.
- Right-click a book, several books, a folder or the empty page for a menu, in Discover too.
- The sidebar keeps categories and tags apart. Categories inside others are always in sight, and every part can be folded away. Library
  catalogue tags such as *BUSINESS & ECONOMICS / Management* are shown as *Management*.
- *Find books* is now *Discover*. It starts with books you might like and what is popular this week, and searches Open Library, with
  descriptions, ratings and links to reviews on Goodreads. *Get this book* finds the best copy on Z-Library
  without leaving the book, and asks for your login only then.
- *Reading* is now *Reading list*: what you are reading, want to read and have completed, and your own lists.
- A book's own page uses the whole width, and shows its categories and tags under the title.
- Descriptions no longer show lines such as *Uploaded by [someone]*, and missing ones come from Open Library.
- *Sort into themes* gives books clear themes, such as Science, Sociology or Sci-fi, in place of library labels.
- *All books* starts with the books you are reading, whatever the order.
- *Reading speed* has its own line in Settings, and the length of every book goes by it. It used to be 240 words a minute for everyone.
- Pointing at a book's status no longer moves the row, and long tags stay inside the panel.
- The **+** beside a book's categories opens a small menu. Ticks count at once, and a new category can be typed there.

### Kindle
- Books that are only on your Kindle are copied into the library when you plug it in. Deleted ones don't come back, and nothing is sent by itself. Turn it off in Settings.
- Covers show in the library of newer Kindles, which hide the folder that covers go in. Books that are there already need sending once more.
- Kindles from 2024 on get books as MOBI. On a 2026 Kindle, Quire's AZW3 books turned the screen white after about ten pages. Send a book again to replace its AZW3; your page in it starts afresh.
- Quire can convert to MOBI.

### On a Mac
- Quire runs on a Mac too. Double-click *Start Quire.command*. It has its own name and icon in the Dock, and a Mac's menus and shortcuts.
- Kindles and Kobos are found, filled, read and ejected on a Mac. This hasn't been tried with a real one yet.
- Passwords are kept in your Mac's Keychain. Covers use the Mac's own fonts, and books that Apple Books keeps as folders can be added.
- Searching Z-Library works on a Mac.

### New look
- A new icon: a row of books, one with a gold bookmark.
- Categories are folders that open as you point at them. They stay in one row: drag it sideways to see more.
- Tags live inside categories. Drag a tag onto a category, or tick it in *Edit*.
- A calmer page: more room, fewer lines and buttons, one title for each page, and filled pills in place of outlined ones.
- **View** above your books holds sorting, covers or list, cover size, folders, reading status, format and rating.
- A book's details show *Read* and *Send to Kindle*. The rest is behind the pencil and the three dots.
- *Add books* also sends to your Kindle, in place of *Upload and send*. The trash is in Settings, which is a small icon beside the name.
- Clicking outside a window or a book's details closes it. Unsaved changes are asked about first.
- Pages change at once, without a fade or a flash.
- A plugged-in Kindle has its own small picture in the sidebar, with a plug beside it. A locked one looks asleep.
- Smaller buttons, and menus in Quire's own style. The sidebar has no scrollbar and no website links, and a thin line parts the folders from your books.
- Nine looks, such as *Midnight* and *Zipped when finished*. Drawn jackets have no outline.

### PDFs
- *PDFs that reflow* handles scanned books. It parts words that were read as one and corrects common scanning slips.

### Extras
- *Design options* is gone. What was picked is now simply part of Quire: *Books with edges*, *Jackets*, *Good places to stop*, *The way back in*,
  *PDFs that reflow*, *New Kindle, same page*, *Teach it once*, *Who's this again?* and the looks. What can be adjusted is in Settings, under *Extras*.
- *Sealed notes* and *Generate* are in Settings under *Not ready yet*.
- Twenty-one that weren't wanted were removed.

### Adding books
- Paste links to essays and articles, and each becomes a book.
- Blank details are filled in from Open Library and Google Books.

### Assistants and sources
- An MCP server, so that an assistant can search the library, find books and send them.
- Z-Library-only search through pinned zlibrary-mcp 1.4.0, replacing the previous catalogue providers.
- Find books has a full-width search bar and optional source star ratings.
- Browser-check/HTML errors, rate limiting and service unavailability are distinguished; quota exhaustion is not inferred.
- Each address is checked when it is typed and again when Quire connects, so that a website can't point it at your own network.
- Messages and logs show only the site part of an address.

### First version
- Library, reader, converting, and sending to a Kindle by USB or email.
- Highlights, notes and your place are saved from the Kindle at each sync.
