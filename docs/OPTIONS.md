# Design options

Every switch in *Design options*, at the bottom of Quire's sidebar. **On** and **off** say how each one starts; a change
is kept with your library.

*Not yet tried* means that nobody has seen that part work on a real Kindle. Try it on one book first.

This page is made from the code by `python docs/make_options.py`. Change the descriptions in `quire/ideas`, not here.

## Looks

| | Starts | On | Off |
|---|---|---|---|
| **Midnight** | on | A darker Quire, close to black, so covers and folders stand out more. | Charcoal. |
| **Frosted panels** | off | Book details, menus and messages become frosted glass, with your covers glowing through. | Panels are solid. |
| **Every folder in glass** | off | All category folders are frosted in their own colour, so you see the books behind the front. | Only purple and grey folders are glass. |
| **Zipped when finished** | on | When you've finished every book in a category, its folder zips shut. Point at it and the zip slides open. | A finished category looks like any other. |
| **Clip a favourite** | on | A category's five-star book is clipped to the front of its folder, like a stamp. | Favourites stay inside. |
| **Author initials** | on | Each author has a small coloured circle with their initial, in the sidebar, the list and a book's details. | Authors are only names. |
| **Tidy list** | on | Books shown as a list sit in one rounded table, with roomier rows and the day you added each. | The list is plain and compact. |
| **Highlights on paper** | on | Each highlight is a sheet of paper with a turned corner. Your own notes are yellow. | Highlights are dark cards. |
| **Drop into a folder** | on | Drag files onto Quire and two big folders wait for them. The one you're over opens. | Two dashed boxes. |
| **Search in the sidebar** | off | The search box moves to the top of the sidebar, so it's there on every page. | Search is in the bar above your books. |

## Covers and shelves

| | Starts | On | Off |
|---|---|---|---|
| **Books with edges** | on | Covers show their pages: thicker for longer books, with a ribbon at your place and a flag for each highlight. | Every cover is flat, whatever the book's length. |
| **Jackets** | on | Books without a cover get one drawn from their own chapters, a line for each. | Books without a cover show their title on a plain colour. |
| **Not for now** | on | Put a book down without calling it finished. It keeps your place and waits under Filter. | A book you've started stays under Reading. |
| **Walk-in categories** | off | All books becomes a shelf for each category, with folders for the categories inside it, in an order you choose. | All books shows your categories as folders, then every book. |

## While you read

| | Starts | On | Off |
|---|---|---|---|
| **Ask in the margin** | off | Highlight something and add a note such as “? who is this”. The next sync brings an answer from the pages before it. *Not yet tried on a real Kindle.* | A note that starts with a question mark is a note like any other. |
| **Bedside** | off | Keeps your Kindle to three books. Bring a fourth and Quire asks which one goes home, with your place kept for when it comes back. *Opening a returned book at your old place is not yet tried on a real Kindle.* | Your Kindle holds as many books as you send. |
| **The fitting** | off | An eye test for type: Quire sends six pairs of paragraphs, you highlight the ones that are easier to read, and later books are set that way. *Not yet tried on a real Kindle, whose own spacing, margin and alignment settings may overrule parts of this.* | Every book keeps its own line spacing, margins and paragraphs. |
| **Favourite scenes** | on | Make a small book of the passages you highlighted, in their full paragraphs and with your notes. The button is on a book’s highlights page. | Highlights are only listed as you marked them. |
| **Sealed notes** | off | Claude reads ahead in the books you choose and leaves notes that open once you’ve passed their last clue. *Not yet tried on a real Kindle.* | No assistant can read your books’ text, and sealed notes stay shut. |
| **Good places to stop** | off | The Kindle’s contents say how long each chapter takes, and long chapters gain stops at the author’s own scene breaks. *Not yet tried on a real Kindle.* | The contents are as the book has them. |
| **Carry on walking** | on | Turns the next stretch of a book into audio, from your Kindle place to the end of the next chapter, for a walk or the washing up. | Books are only for reading. |
| **The way back in** | off | After two weeks away from a book, a two-page reminder appears on your Kindle: where you stopped, what you marked and who comes next. *Not yet tried on a real Kindle.* | A book you left waits at your place, without a reminder. |
| **Who's this again?** | off | When someone in a book comes back after a long time, their name opens the sentences that first introduced them. *Not yet tried on a real Kindle.* | Books go to your Kindle without these notes. |
| **Words that come back** | off | Highlight a word, and the next book you send that uses it links it to the sentence where you first met it. *Not yet tried on a real Kindle.* | A highlighted word stays an ordinary highlight. |

## Finding and choosing

| | Starts | On | Off |
|---|---|---|---|
| **What do my books say about this?** | on | Type a thought and get the passages about it from every book you own. | There's no page for searching inside your books. |
| **Can I read this on my Kindle?** | on | Get one honest answer for a title: you own it, it's free, borrow it, or buy it. | Find free books only searches the free catalogues. |
| **Your books' reading list** | on | Collect the books recommended inside the books you've read, with the sentence that does it. | Books mentioned in your books aren't collected. |
| **Blind tasting** | off | Can’t decide what’s next? Quire sends the openings of up to five unread books without their names, and you highlight the one to carry on with. *Not yet tried on a real Kindle.* | You choose your next book by its title and cover. |
| **Pick your translator** | on | Compare the opening of a classic in its free translations, without the names, and keep the one you like. | Each translation is just another search result. |

## Looking after your books

| | Starts | On | Off |
|---|---|---|---|
| **Page clips** | on | Saves the screenshots you take on your Kindle each time it syncs, and files each one with its book. *Not yet tried on a real Kindle.* | Screenshots stay on the Kindle. |
| **Which copy is better?** | on | Compares two copies of a book for missing chapters, scanning errors, pictures and wording, and says which to keep. | You'd have to open both copies and look for yourself. |
| **A second copy that proves itself** | on | Keep everything on a USB stick or in a cloud folder too, and check every week that each book there opens. Set it up first. | Your books are only in your library folder. |
| **That wasn't me reading** | on | Keep your place when the Kindle was only turned to the notes or the last page for a moment. | Your place is wherever the Kindle was last open. |
| **Did it open?** | on | Ask about a new book that your Kindle calls finished within minutes, because it may have opened as a blank page. *Not yet tried with a book that opens blank on a real Kindle.* | A book that opened blank is marked as finished. |
| **PDFs that reflow** | off | Makes a copy of a PDF whose text fits the Kindle's screen. Pages with tables or formulas stay pictures. So do scans, unless you use their text. *A copy made from a PDF hasn't been read on a real Kindle yet.* | A PDF goes to the Kindle as it is, with pages you have to zoom into. |
| **New Kindle, same page** | on | Keep each book exactly as it is on your Kindle, with your page and highlights, ready for a new Kindle. *Quire keeps everything needed, but no Kindle has been seen opening such a copy at the same page yet.* | A new Kindle gets fresh copies that start at the beginning. |
| **Swap in a better copy** | on | Gives a book a new file and keeps its details, place and highlights. You see first which highlights fit. | A new copy comes in as a separate book, without your highlights. |
| **Teach it once** | on | When you correct an author, series, publisher or tag, Quire offers to do the same to your other books. | A correction changes only the book you edited. |
| **Fix a typo from the Kindle** | off | Highlight wrong words on the Kindle and note “fix their”. Quire shows the sentence and corrects the book when you say so. *Not yet tried on a real Kindle.* | A note that says “fix” is a note like any other. |
