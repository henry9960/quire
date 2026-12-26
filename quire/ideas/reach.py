"""Can I read this on my Kindle? One answer: you own it, it's free, borrow it, or buy it. Goes online only when asked."""
from __future__ import annotations

import json
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.client import HTTPException

from flask import request

from .. import online
from ..devices.base import PROFILES
from ..util import QuireError, match_key
from . import Idea
from ._finding import same_author, same_title, title_key

# name in a sentence, how long copyright lasts (years after death, or None for the US rule), Amazon, Kobo, ebooks.com
COUNTRIES = {
    "uk": ("the UK", 70, "www.amazon.co.uk", "gb/en"), "ie": ("Ireland", 70, "www.amazon.co.uk", "ie/en"),
    "us": ("the US", None, "www.amazon.com", "us/en"), "ca": ("Canada", 70, "www.amazon.ca", "ca/en"),
    "au": ("Australia", 70, "www.amazon.com.au", "au/en"), "eu": ("the EU", 70, "www.amazon.com", "ww/en"),
}
NAMES = {"uk": "United Kingdom", "ie": "Ireland", "us": "United States", "ca": "Canada", "au": "Australia", "eu": "Another EU country"}
WORDS = "{words}"
NEWER = "A newer edition or translation can have its own."


class Reach(Idea):
    key, group = "reach", "Finding and choosing"
    label = "Can I read this on my Kindle?"
    what = "Get one honest answer for a title: you own it, it's free, borrow it, or buy it."
    off = "Off: Find free books only searches the free catalogues."
    default = True

    def routes(self):
        return [("GET", "/ask", self.ask), ("POST", "/online", self.online), ("GET", "/settings", self.settings), ("PUT", "/settings", self.save)]

    def settings(self) -> dict:
        kept = self.lib.setting("reach") or {}
        country = kept.get("country")
        return {"country": country if country in COUNTRIES else "uk", "library": kept.get("library") or "", "countries": NAMES}

    def save(self):
        d = request.get_json(silent=True) or {}
        address = str(d.get("library") or "").strip()[:500]
        if d.get("country") not in COUNTRIES:
            raise QuireError("Choose a country from the list.")
        if address and (not re.match(r"https://[^\s/]+", address) or WORDS not in address):
            raise QuireError(f"The library's address has to start with https:// and have {WORDS} where the search words go.")
        self.lib.set_setting("reach", {"country": d["country"], "library": address})
        return self.settings()

    # -- what is known without going online ----------------------------------------------------
    def ask(self):
        title, author = (" ".join(request.args.get(k, "").split())[:200] for k in ("title", "author"))
        if not title and not author:
            raise QuireError("Enter a title or an author.")
        country = self.settings()["country"]
        return {"title": title, "author": author, "country": COUNTRIES[country][0], "owned": self.owned(title, author),
                "links": self.links(title, author, country)}

    def owned(self, title: str, author: str) -> list[dict]:
        """Library books this could mean. One box may hold a title, an author or both."""
        want, out = set(match_key(f"{title} {author}").split()) - {"by", "the", "a", "an"}, []
        books: dict[int, tuple] = {}
        for i, name, writer in self.lib.db.execute("SELECT b.id, b.title, coalesce(a.name, '') FROM books b "
                                                   "LEFT JOIN authors a ON a.book=b.id ORDER BY b.id, a.pos"):
            books.setdefault(i, (name, []))[1].append(writer)
        for i, (name, writers) in books.items():
            own, people = set(title_key(name).split()), [set(match_key(w).split()) for w in writers if w]
            rest = want - set(match_key(name).split())
            if title and same_title(name, title) and any(same_author(author, w) for w in writers):
                out.append(i)
            elif title and not author and (want in people or own <= want | {"the", "a", "an"} and rest and any(rest <= p for p in people)):
                out.append(i)
            elif not title and any(same_author(author, w) for w in writers if w):
                out.append(i)
        return [self.how(b) for b in self.lib.rows(out[:12])]

    def how(self, book: dict) -> dict:
        """Whether a Kindle opens the copy that is here."""
        kinds, first = book["formats"], PROFILES["kindle"][0]
        free = [f["format"] for f in kinds if not f["drm"]]
        state, text = "no", "The file you have can't be opened on a Kindle, and Quire can't convert it."
        if self.service.source_for(book, first) or any(f in PROFILES["kindle"] and f != "kfx" for f in free):
            state, text = "yes", "You have a copy your Kindle can open."
            if not self.service.source_for(book, first) and not set(free) & {"azw3", "azw", "mobi", "prc", "txt"}:
                text = "You have it as a PDF. Your Kindle opens it, but the text won't resize."
        elif "kfx" in free:
            state, text = "maybe", ("You have it only as KFX, which is Amazon's own format. "
                                    "It may not open when copied over, and Quire can't convert it.")
        elif kinds and not free:
            amazon = any(f["format"] in PROFILES["kindle"] and f["format"] != "pdf" for f in kinds)
            state, text = "locked", "Your copy is locked with DRM. " + (
                "It opens only on a Kindle signed in to the account that bought it." if amazon else
                "It opens only in the app it was bought for, not on a Kindle.")
        return {"id": book["id"], "title": book["title"], "authors": book["authors"], "state": state, "text": text}

    def links(self, title: str, author: str, country: str) -> dict:
        words = urllib.parse.quote(f"{title} {author}".strip(), safe="")
        overdrive = {"name": "Search OverDrive, which is behind Libby", "url": f"https://www.overdrive.com/search?q={words}"}
        _, _, amazon, kobo = COUNTRIES[country]
        library = (self.lib.setting("reach") or {}).get("library")
        libby = ("Many Libby loans can be sent on to a Kindle in the US. Libby offers it when you borrow, if the publisher allows it."
                 if country == "us" else
                 "Libby can't send loans to a Kindle outside the US. You'd read it in the Libby app on a phone or tablet instead.")
        return {
            "borrow": {"text": libby, "to": [*([{"name": "Search your library", "url": library.replace(WORDS, words)}] if library else []),
                                             overdrive]},
            "buy": [
                {"name": "Kindle Store", "url": f"https://{amazon}/s?k={words}&i=digital-text",
                 "text": "If it's sold there, it arrives on your Kindle by itself."},
                {"name": "Kobo", "url": f"https://www.kobo.com/{kobo}/search?query={words}",
                 "text": "Often locked with DRM, and then it won't go on a Kindle. Check the book's details for \u201cDRM-free\u201d first."},
                {"name": "eBooks.com", "url": f"https://www.ebooks.com/SearchApp/SearchResults.net?term={words}",
                 "text": "Many are locked with DRM and won't go on a Kindle. The ones marked DRM-free will."}],
        }

    # -- online, when the person asks ------------------------------------------------------------
    def online(self):
        d = request.get_json(silent=True) or {}
        title, author = (" ".join(str(d.get(k) or "").split())[:200] for k in ("title", "author"))
        if not title and not author:
            raise QuireError("Enter a title or an author.")
        with ThreadPoolExecutor(1) as pool:
            facts = pool.submit(self.facts, title, author)
            found = self.service.finder.search(f"{title} {author}".strip())
        if title and author:  # a search by both already; keep only what is that book
            found["results"] = [f for f in found["results"] if alike(f, title, author)]
        elif title:
            found["results"].sort(key=lambda f: title_key(f["title"]) != title_key(title))
        country = self.settings()["country"]
        try:
            known = facts.result()
            law = verdict(known, country)
            if known and known["title"] and not author:  # it may have found another book of that name
                law["text"] += f" That is for \u201c{known['title']}\u201d by {' and '.join(w['name'] for w in known['writers']) or 'an unnamed author'}."
        except (OSError, ValueError, KeyError, TypeError, AttributeError, HTTPException):
            law = {"state": "unknown", "text": "Open Library couldn't be reached, so Quire can't tell whether it's still in copyright."}
        return {"results": found["results"][:8], "problems": found["problems"], "copyright": law, "country": COUNTRIES[country][0]}

    def facts(self, title: str, author: str) -> dict | None:
        """The book as Open Library has it: who wrote it, when they died, and when it first came out."""
        ask = {"limit": "8", "fields": "title,author_name,author_key,first_publish_year"}
        ask |= {k: v for k, v in (("title", title), ("author", author)) if v and title and author} or {"q": title or author}
        docs = json.loads(online._get("https://openlibrary.org/search.json?" + urllib.parse.urlencode(ask), 5_000_000)).get("docs", [])
        doc = next((x for x in docs if x.get("author_key") and fits(x, title, author)), None)
        if doc is None:
            return None
        writers = []
        for key, name in list(zip(doc["author_key"], doc.get("author_name", [])))[:2]:
            if re.fullmatch(r"OL\d+A", key):
                a = json.loads(online._get(f"https://openlibrary.org/authors/{key}.json", 5_000_000))
                writers.append({"name": name, "died": year(a.get("death_date")), "born": year(a.get("birth_date"))})
        # A name typed as a title finds any one of that person's books, and its year says nothing about the others.
        by_name = not author and not same_title(doc["title"], title) and set(match_key(title).split()) in [
            set(match_key(a).split()) for a in doc.get("author_name", [])]
        one = title and not by_name
        return {"writers": writers, "more": len(doc["author_key"]) > len(writers), "title": doc["title"] if one else "",
                "published": doc.get("first_publish_year") if one else None}


def alike(f: dict, title: str, author: str) -> bool:
    return same_title(f["title"], title) and any(same_author(author, a) for a in f["authors"] or [""])


def fits(doc: dict, title: str, author: str) -> bool:
    names, own = doc.get("author_name", []), title_key(doc.get("title", ""))
    if title and author:
        return same_title(doc.get("title", ""), title) and any(same_author(author, a) for a in names)
    want, people = set(match_key(title or author).split()), [set(match_key(a).split()) for a in names]  # a title, an author, or both in one box
    rest = want - set(match_key(doc.get("title", "")).split()) - {"by"}
    return bool(own) and (same_title(doc["title"], title) or want in people or set(own.split()) <= want and any(rest <= p for p in people))


def year(text) -> int | None:
    found = re.findall(r"\b(1\d{3}|20\d\d)\b", str(text or ""))
    return int(found[-1]) if found else None


def verdict(facts: dict | None, country: str, today: int | None = None) -> dict:
    """What is known about its copyright, and what isn't. Always "probably": dates in catalogues can be wrong."""
    today, (place, after, *_) = today or datetime.now().year, COUNTRIES[country]
    say = lambda state, text: {"state": state, "text": text}  # noqa: E731
    if not facts or not facts["writers"]:
        return say("unknown", f"Open Library doesn't have this book, so Quire can't tell whether it's still in copyright in {place}.")
    out, names = facts["published"], " and ".join(w["name"] for w in facts["writers"])
    if after is None:
        if not out:
            return say("unknown", f"In {place} it depends on when a book came out, and Quire doesn't know that here.")
        if any(w.get("born") and out < w["born"] + 5 for w in facts["writers"]):
            return say("unknown", f"Open Library says it first came out in {out}, which can't be right for {names}. So Quire can't tell.")
        if today > out + 95:
            return say("free", f"Probably out of copyright in {place}: it first came out in {out}, and copyright lasts 95 years from then. {NEWER}")
        return say("not", f"Probably still in copyright in {place}, until the end of {out + 95}. Open Library says it first came out in {out}."
                   + (" Some books from before 1964 lost theirs early." if out < 1964 else ""))
    died = [w["died"] for w in facts["writers"]]
    known = all(died) and not facts["more"]
    if not known and out and out + after >= today:  # whoever wrote it was almost certainly alive then
        return say("not", f"Probably still in copyright in {place}. Open Library says it first came out in {out}, "
                   f"and copyright lasts until {after} years after the author's death.")
    if not known:
        return say("unknown", f"Copyright in {place} lasts until {after} years after the author's death, "
                   f"and Open Library doesn't say when {names} died. So Quire can't tell.")
    last = max(died)
    when = f"{names} died in {last}" if len(died) == 1 else f"the last of its authors died in {last}"
    if today > last + after or country == "ca" and last < 1972:
        rule = "before 1972" if country == "ca" and today <= last + after else f"more than {after} years ago"
        spain = " Spain counts 80 years for authors who died before 1988." if country == "eu" and last < 1988 and today <= last + 80 else ""
        return say("free", f"Probably out of copyright in {place}: {when}, {rule}.{spain} {NEWER}")
    return say("not", f"Probably still in copyright in {place}, until the end of {last + after}: {when}, "
               f"and copyright lasts {after} years after that.")
