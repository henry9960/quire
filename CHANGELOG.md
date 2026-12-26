# Changes

## 26 December 2026

### Starting
- Nothing has to be installed first. If a computer has no suitable Python, *Start Quire* fetches one for itself.
- *Find books* sets itself up the first time you open it, with everything it needs.
- Type your Z-Library login in *Find books* or Settings. A `.env` file still works, but isn't needed.
- *Find books* has its search at the top, and empty pages are centred. Without a Kindle, the sidebar shows one with its cable.

### Your library
- Click a highlight or note to open the book in Quire at those words. Your place in the book stays where it was until you turn a page.
- Highlights show their page. When the Kindle gave only a location, it is about where the page would be in print.
- A book that Apple Books keeps as a folder is no longer added twice.
- A selected book lifts a little and a blue ribbon drops into it.
- A book's details open in a side panel that slides in from the right edge, lit by the colours of its cover. Status, length and categories are a tidy list.
- The **+** beside a book's categories opens a small menu. Ticks count at once, and a new category can be typed there.

### Kindle
- Covers show in the library of newer Kindles, which hide the folder that covers go in. Books that are there already need sending once more.
- Kindles from 2024 on get books as MOBI. On a 2026 Kindle, Quire's AZW3 books turned the screen white after about ten pages. Send a book again to replace its AZW3; your page in it starts afresh.
- Quire can convert to MOBI.

### On a Mac
- Quire runs on a Mac too. Double-click *Start Quire.command*. It has its own name and icon in the Dock, and a Mac's menus and shortcuts.
- Kindles and Kobos are found, filled, read and ejected on a Mac. This hasn't been tried with a real one yet.
- Passwords are kept in your Mac's Keychain. Covers use the Mac's own fonts, and books that Apple Books keeps as folders can be added.
- *Find books* works on a Mac.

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
