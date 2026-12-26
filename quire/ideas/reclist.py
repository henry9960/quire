"""Your books' reading list: the books that the books you own recommend, with the sentence that does it.

A wrong entry is worse than a missed one, so a title counts only when it is set apart, in italics or quotation marks, and the words
around it say that it is a book. English wording only.
"""
from __future__ import annotations

import re

from flask import request

from ..booktext import blocks
from ..epub import Epub, parse_html
from ..util import QuireError, local, match_key
from ..xhtml import clean
from . import Idea
from ._finding import Reached, own_words, reading, same_author, same_title, surname, title_key

OPEN, SHUT = "\ue8f1", "\ue8f2"  # put around italics while a page is read; no book uses these letters
UP = "A-Z\u00c0-\u00d6\u00d8-\u00de\u0100\u0106\u010c\u0112\u0141\u015a\u0160\u0179\u017b\u017d"
_LAST = rf"[{UP}][\w\u2019'\-]*\w"
_PART = rf"(?:[{UP}]\.(?:\s?[{UP}]\.)*|{_LAST}|van|von|de|der|den|du|la|le|di|da|del|ibn|al)"
NAME = rf"(?:[{UP}]\.(?:\s?[{UP}]\.)*|{_LAST})(?:\s{_PART}){{0,3}}\s{_LAST}"  # two words or more
ITALIC = rf"{OPEN}(?P<i>[^{OPEN}{SHUT}]{{2,160}}){SHUT}"
QUOTE = "[\u201c\"](?P<q>[^\u201c\u201d\"]{2,120})[\u201d\"]"
TITLE = rf"(?:{ITALIC}|{QUOTE})"
NOUN = (r"(?:book|novel|novella|memoir|autobiography|biography|paperback|hardback|thriller|classic|"
        r"short story collection|collection of (?:stories|essays|poems))")
SAYS_BOOK = re.compile(r"\b(?:(?:re-?)?read(?:s|ing|er|ers)?|recommend(?:s|ed|ing|ation)?|books?|novels?|novellas?|memoirs?|author|"
                       r"(?:auto)?biograph(?:y|ies)|paperback|hardback|bookshops?|bookstores?|"
                       r"librar(?:y|ies)|bestsell(?:er|ing)|chapters?|essays|published|publisher|"
                       r"wrote|writes)\b", re.I)
IS_BOOK = re.compile(rf"\b{NOUN}s?\b|\brecommend", re.I)
OTHERS = re.compile(r"\b(?:films?|movies?|cinema|albums?|songs?|singles?|operas?|ballets?|symphon(?:y|ies)|concertos?|sonatas?|paintings?|painted|"
                    r"portraits?|sculptures?|directed|director|starring|soundtracks?|episodes?|television|TV|sitcoms?|"
                    r"ships?|boats?|yachts?|aboard|sailed|frigates?|sang|sung|sing|played|"
                    r"hymns?|carols?|orchestra|concert|theatre|galler(?:y|ies)|museum|exhibition|posters?|hung|"
                    r"newspapers?|magazines?|journals?|articles?|podcasts?|video ?games?)\b", re.I)
PAPER = re.compile(r"\b(?:times|guardian|post|journal|magazine|review|news|herald|tribune|gazette|telegraph|observer|economist|new yorker|vogue|"
                   r"geographic|le monde|le figaro|der spiegel|scientific american|quarterly|weekly|daily|proceedings|bulletin|transactions|atlantic|spectator|independent|chronicle)\b", re.I)
LISTS = re.compile(r"^\W*(?:(?:suggest\w*|recommend\w*|further|more|additional|selected?) (?:further )?(?:reading|books)|"
                   r"(?:select(?:ed)? |short |a )*bibliography|reading list|works cited|books? (?:mentioned|cited)|references)\b", re.I)
SMALL = set("a an the and but or nor of in on at to for from by with as into over is de la le du".split())
LEADS = r"^(?:In|From|Read|Reading|See|And|But|Like|With|On|For|To|As|When|If|It|He|She|Then|That|This|Both|Even)\s"
BY = re.compile(rf"{TITLE}[,;]?\s(?:\((?:\d{{4}}|[^()]{{1,40}},? \d{{4}})\),?\s)?(?:written )?by\s(?P<name>{NAME})")
WHOSE = re.compile(rf"(?P<name>{NAME}|{_LAST})[\u2019']s?\s(?:(?:\w+\s){{0,4}}{NOUN},?\s)?{TITLE}")
# "Bach's Goldberg Variations" needs more than a book somewhere near: it has to be read, or be called a book.
READING = re.compile(r"\b(?:(?:re-?)?read(?:s|ing)?|recommend(?:s|ed|ing)?)\b[^.,;:!?]{0,30}$", re.I)
IS_ONE = re.compile(rf"^[,\s{SHUT}\u201d\"]*(?:is|was|remains)\s(?:still\s|perhaps\s|probably\s)?"
                    rf"(?:an?|the|his|her|my|their|one of the)\s(?:\w+\s){{0,3}}?{NOUN}s?\b", re.I)
CALLED = re.compile(rf"\b(?:{NOUN}s?,?\s(?:(?:called|titled|entitled|named)\s)?|(?:re-?)?(?:read|reading)\s|recommend(?:s|ed|ing)?\s){ITALIC}", re.I)
STOPS = re.compile("[.!?\u2026][\"\u201d\u2019')\ue8f2]*\\s+(?=[\"\u201c\u2018'(\ue8f1]*[A-Z\u00c0-\u00de0-9])")
SHORTENED = re.compile(r"(?:\b(?:Mr|Mrs|Ms|Dr|St|Prof|Rev|Sir|vs|vol|no|ed|eds|pp?|cf|e\.g|i\.e|etc|Jr|Sr|trans|[A-Z]))\.$", re.I)


def sentence(text: str, a: int, b: int) -> str:
    """The sentence around these letters."""
    low, high = max(0, a - 1500), min(len(text), b + 1500)  # some books are one enormous paragraph
    ends = [m.end() for m in STOPS.finditer(text, low, high) if not SHORTENED.search(text[max(0, m.start() - 12):m.start() + 1])]
    start = max((e for e in ends if e <= a), default=low)
    end = min((e for e in ends if e >= b), default=high)
    shown = re.sub(f"[{OPEN}{SHUT}]", "", text[start:end]).strip()
    return shown if len(shown) <= 420 else shown[:420].rsplit(" ", 1)[0] + "\u2026"


def tidy(title: str) -> str:
    return " ".join(re.sub(f"[{OPEN}{SHUT}]", "", title).split()).strip(" .,;:")


def titled(title: str, share: float) -> bool:
    """Whether this could be the title of a book rather than a word said with emphasis. `share` of its longer words need a capital."""
    words = re.findall(r"[^\W_][\w\u2019'\-]*", title)
    if not words or len(words) > 16 or len(title) > 120 or not (title[0].isupper() or title[0].isdigit()):
        return False
    if PAPER.search(title) or re.search(r"[!?]\s+\w.*[!?.]$", title):  # a newspaper, or something somebody shouted
        return False
    big = [w for w in words[1:] if w.lower() not in SMALL]
    return sum(w[0].isupper() or w[0].isdigit() for w in big) >= len(big) * share


def mentions(text: str) -> list[tuple]:
    """[(title, author, sentence)] in one paragraph, with its italics marked."""
    out, taken = [], []

    def add(m, title, author, share):
        if any(a < m.end() and m.start() < b for a, b in taken) or not titled(title, share):
            return
        said = sentence(text, m.start(), m.end())
        if OTHERS.search(said.replace(title, " ")):
            return
        taken.append(m.span())
        out.append((title, author, said))
    for m in BY.finditer(text):
        title = tidy(m["i"] or m["q"])
        said = sentence(text, m.start(), m.end()).replace(title, " ")
        if (SAYS_BOOK.search(re.sub(f"[{OPEN}{SHUT}]", "", text).replace(title, " ")) if m["i"] else IS_BOOK.search(said)):
            add(m, title, tidy(m["name"]), 0 if m["i"] else 1)
    for m in WHOSE.finditer(text):
        title, name = tidy(m["i"] or m["q"]), re.sub(LEADS, "", tidy(m["name"]))
        # Somebody reads "Tom's Diary" or "Ann's Letters" without either being a book.
        reads = (" " in title or " " in name) and READING.search(text[max(0, m.start("name") - 60):m.start("name")])
        plain = re.search(rf"\b{NOUN}\b", m[0].replace(title, " "), re.I) or reads or IS_ONE.match(text[m.end():m.end() + 200])
        if name not in ("It", "He", "She", "That", "There", "What", "Here", "Let", "Who", "One") and plain:
            add(m, title, name, .6 if m["i"] else 1)
    for m in CALLED.finditer(text):
        title = tidy(m["i"])
        if len(title.split()) > 1 and title_key(title) != match_key(title).split()[0]:
            add(m, title, "", .6)
    return out


def listed(text: str) -> tuple | None:
    """(title, author, the entry) from one line of a bibliography."""
    m = re.search(ITALIC, text)
    if not m or re.search("[\u201c\"\u2018]", text[:m.start()]):
        return None
    if re.search(r"\b\d+\s?\(\d{4}\)|^,?\s*\d{1,3}\b|\bvol\b|\bno\. ?\d", text[m.end():], re.I):  # an article, and the journal it was in
        return None
    title, before, after = tidy(m["i"]), text[:m.start()], text[m.end():]
    if not title[:1].isalnum() or title[0].islower() or PAPER.search(title) or len(title) > 160:
        return None
    first = re.match(rf"\W*(?P<last>(?:(?:van|von|de|der|la|le|du)\s)*{_LAST}(?:\s{_LAST})?),\s(?P<given>{_PART}(?:\s{_PART})*)", before)
    plain = re.match(rf"\W*(?P<name>{NAME})", before) or re.match(rf"[\s,(]*by\s(?P<name>{NAME})", after)
    author = f"{first['given']} {first['last']}" if first else re.sub(r"['\u2019]s$", "", plain["name"]) if plain else ""
    return (title, author, tidy(text) + ".") if author else None


def slanted(book: Epub) -> set[str]:
    """The class names this book's styles use for italics."""
    out = set()
    for item in book.items.values():
        if item.type == "text/css" or item.href.lower().endswith(".css"):
            try:
                css = book.read(item.href).decode("utf-8", "ignore")
            except (KeyError, QuireError):
                continue
            for names, _ in re.findall(r"([^{}]{1,2000})\{([^{}]*font-style\s*:\s*(?:italic|oblique)[^{}]*)\}", css[:2_000_000]):
                out |= set(re.findall(r"(?:^|[\s,])(?:span|i|em|cite)?\.([\w-]+)\s*(?=,|$)", names))
    return out


def italics(book: Epub, text) -> dict[int, str]:
    """{passage: its text with the italics marked} for the passages that have some."""
    numbers, out, classes = {(p.part, p.at): n for n, p in enumerate(text.passages)}, {}, slanted(book)
    for part, item in enumerate(book.spine):
        try:
            root = clean(parse_html(book.read(item.href)))
        except (KeyError, QuireError):
            continue
        any_ = False
        for el in root.iter():
            name, styled = local(el).lower(), classes & set((el.get("class") or "").split()) or "italic" in (el.get("style") or "")
            if name in ("i", "em", "cite") or name == "span" and styled:
                inside = "".join(el.itertext())
                if inside.strip() and OPEN not in inside and not any(local(x).lower() in ("p", "div", "br", "li") for x in el.iter()):
                    any_ = True
                    el.text, el.tail = OPEN + (el.text or ""), SHUT + (el.tail or "")
        if any_:
            for at, (_, shown, _) in enumerate(blocks(root)):
                n = numbers.get((part, at))
                if OPEN in shown and n is not None:
                    shown = re.sub(f"{OPEN}(\\s*)", rf"\1{OPEN}", re.sub(f"(\\s*){SHUT}", rf"{SHUT}\1", re.sub(f"{SHUT}(\\s*){OPEN}", r"\1", shown)))
                    out[n] = shown
    return out


class Reclist(Idea):
    key, group = "reclist", "Finding and choosing"
    label = "Your books' reading list"
    what = "Collect the books recommended inside the books you've read, with the sentence that does it."
    off = "Off: books mentioned in your books aren't collected."
    default = studies = True
    schema = """
    CREATE TABLE IF NOT EXISTS reclist_found(book INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE, passage INTEGER NOT NULL,
      title TEXT NOT NULL, author TEXT NOT NULL, said TEXT NOT NULL, listed INTEGER NOT NULL, chapter TEXT NOT NULL, percent REAL NOT NULL);
    CREATE INDEX IF NOT EXISTS reclist_book ON reclist_found(book);
    CREATE TABLE IF NOT EXISTS reclist_no(title TEXT NOT NULL, author TEXT NOT NULL, PRIMARY KEY(title, author))"""

    def __init__(self, service):
        super().__init__(service)
        self.reached = Reached(service)

    def routes(self):
        return [("GET", "/list", self.list), ("POST", "/no", self.no), ("PUT", "/whole", self.whole)]

    def study(self, book_id, text):
        try:
            path, kind = self.service.readable(book_id)
            marks = {}
            if kind == "epub":
                with Epub(path) as book:
                    marks = italics(book, text)
        except QuireError:
            marks = {}
        own, starts, rows, heading = own_words(text), {c.start: c.title for c in text.chapters}, [], ""
        chapter = getattr(text.chapter(own.start), "title", "")
        for n in own:
            p = text.passages[n]
            if n in starts:
                chapter, heading = starts[n], ""
            if p.kind in ("h1", "h2"):
                heading = p.text
            shown = marks.get(n, p.text)
            in_list = bool(LISTS.search(chapter) or LISTS.search(heading))
            found = [listed(shown)] if in_list and p.kind[:1] != "h" else [] if p.kind[:1] == "h" else mentions(shown)
            rows += [(book_id, n, t, a, said, in_list, chapter, text.percent(n)) for t, a, said in filter(None, found)]
        with self.lib.tx() as db:
            db.execute("DELETE FROM reclist_found WHERE book=?", (book_id,))
            if db.execute("SELECT 1 FROM books WHERE id=?", (book_id,)).fetchone():
                db.executemany("INSERT INTO reclist_found VALUES(?,?,?,?,?,?,?,?)", rows)

    def list(self):
        db, whole = self.lib.db, set(self.lib.setting("reclist_whole") or [])
        rows = db.execute("SELECT * FROM reclist_found ORDER BY listed, book, passage").fetchall()
        books, last = {b["id"]: b for b in self.lib.rows({r["book"] for r in rows})}, {}
        have = {}
        for i, title, author in db.execute("SELECT b.id, b.title, coalesce(a.name, '') FROM books b LEFT JOIN authors a ON a.book=b.id"):
            have.setdefault(title_key(title), []).append((i, title, author))
        refused, groups, unread = db.execute("SELECT title, author FROM reclist_no").fetchall(), {}, {}
        for r in rows:
            b, key = books.get(r["book"]), title_key(r["title"])
            if b is None or key == title_key(b["title"]) or r["author"] and any(same_author(r["author"], a) for a in b["authors"]):
                continue  # its own title, or the author's other books
            if b["id"] not in last:
                at, state = self.reached.last(b)
                last[b["id"]] = None if b["id"] in whole else -1 if state == "unread" else at
            if b["status"] != "read":  # these can be opened up, or closed again
                unread.setdefault(b["id"], {"id": b["id"], "title": b["title"], "whole": b["id"] in whole, "more": 0})
            if last[b["id"]] is not None and r["passage"] > last[b["id"]]:
                unread[b["id"]]["more"] += 1
                continue
            entry = next((e for e in groups.setdefault(key, []) if same_author(e["author"], r["author"]) and same_title(e["title"], r["title"])), None)
            if entry is None:
                entry = {"key": key, "title": r["title"], "author": "", "said": [], "listed": True}
                groups[key].append(entry)
            if len(r["author"]) > len(entry["author"]):
                entry["author"] = r["author"]
            entry["listed"] &= bool(r["listed"])
            if not any(s["text"] == r["said"] for s in entry["said"]):
                entry["said"].append({"book": b["id"], "title": b["title"], "text": r["said"], "chapter": r["chapter"], "percent": r["percent"]})
        out = []
        for e in (e for group in groups.values() for e in group):
            if any(n["title"] == e["key"] and n["author"] in ("", surname(e["author"])) for n in refused):
                continue
            e["books"] = len({s["book"] for s in e["said"]})
            e["owned"] = next((i for i, t, a in have.get(e["key"], []) if same_author(a, e["author"]) and same_title(t, e["title"])), None)
            out.append(e)
        out.sort(key=lambda e: (e["listed"], bool(e["owned"]), -e["books"], e["title"].casefold()))
        unread = sorted((b for b in unread.values() if b["more"] or b["whole"]), key=lambda b: b["title"].casefold())
        return {"entries": out, "unread": unread, "reading": reading(self)}

    def no(self):
        d = request.get_json(silent=True) or {}
        row = title_key(str(d.get("title") or "")), surname(str(d.get("author") or ""))
        if not row[0]:
            raise QuireError("The request wasn't understood.")
        with self.lib.tx() as db:
            db.execute("DELETE FROM reclist_no WHERE title=? AND author=?" if d.get("undo") else "INSERT OR IGNORE INTO reclist_no VALUES(?,?)", row)
        return {"ok": True}

    def whole(self):
        ids = (request.get_json(silent=True) or {}).get("ids")
        if not isinstance(ids, list) or not all(type(i) is int for i in ids):
            raise QuireError("The request wasn't understood.")
        self.lib.set_setting("reclist_whole", ids)
        return self.list()
