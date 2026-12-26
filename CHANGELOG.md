# Changes

## 26 December 2026

### New look
- Categories are folders that open as you point at them. Covers fly out when you open one.
- Tags live inside categories. Drag a tag onto a category, or tick it in *Edit*.
- **Filter** above your books: reading status, format and rating. *Finished* and *Not started* have left the sidebar.
- Settings is a small icon beside the name. *Upload and send* is below the Kindle at the bottom of the sidebar.
- Smaller buttons, and menus in Quire's own style. The sidebar has no scrollbar, and a thin line parts the folders from your books.
- Ten looks in *Design options*, such as *Midnight* and *Zipped when finished*. Drawn jackets have no outline.

### PDFs
- *PDFs that reflow* handles scanned books. It parts words that were read as one and corrects common scanning slips.

### Design options
- Seven extras are now simply part of Quire: *Books with edges*, *Jackets*, *Good places to stop*, *The way back in*,
  *PDFs that reflow*, *New Kindle, same page* and *Teach it once*. What can be adjusted is in Settings, under *Extras*.
- The panel keeps the looks and *Who's this again?* They all start on, except *Every folder in glass*. See [docs/OPTIONS.md](docs/OPTIONS.md).
- *Sealed notes* and *Generate* are listed as not ready yet, and can't be turned on.
- Twenty that weren't wanted were removed.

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
