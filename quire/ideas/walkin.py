"""Walk-in categories: All books as shelves, with a folder for each category inside another."""
from __future__ import annotations

from flask import request

from ..library import SORTS
from ..util import QuireError
from . import Idea

SHELF = 12  # books shown on one shelf before "See all"
PEEP = 3    # covers in a folder


class WalkIn(Idea):
    key, group = "walkin", "Covers and shelves"
    label = "Walk-in categories"
    what = "All books becomes a shelf for each category, with folders for the categories inside it, in an order you choose."
    off = "Off: All books is one long grid, and categories are only in the sidebar."
    default = True

    def routes(self):
        return [("GET", "/shelves", self.shelves), ("PUT", "/order", self.order)]

    def shelves(self):
        """The shelves of All books, or one category as a shelf of its own. Books are named by id and sent once each."""
        a = request.args
        inside, room = a.get("category", type=int), min(5000, max(1, a.get("room", 60, int)))
        own = {ident: n for n, ident in enumerate(self.lib.setting("walkin_order") or [])}
        cats = sorted(self.lib.categories(), key=lambda c: own.get(c["id"], len(own)))  # those never moved stay in ABC order, at the end
        under: dict = {}
        for c in cats:
            under.setdefault(c["parent"], []).append(c)
        order = SORTS.get(a.get("sort", ""), SORTS["added"]).format(d="DESC" if a.get("desc") == "1" else "ASC")
        rank, covered = {}, set()
        for n, (book, cover) in enumerate(self.lib.db.execute(f"SELECT b.id, b.cover FROM books b ORDER BY {order}")):
            rank[book] = n
            if cover:
                covered.add(book)
        books: dict[int, list] = {c["id"]: [] for c in cats}
        for c, book in self.lib.db.execute("SELECT category, book FROM shelved"):
            if c in books and book in rank:
                books[c].append(book)
        for held in books.values():
            held.sort(key=rank.get)

        def below(c) -> set:
            return set(books[c["id"]]).union(*(below(x) for x in under.get(c["id"], [])))

        def named(c) -> dict:
            return {k: c[k] for k in ("id", "name", "colour", "parent", "count")}

        def shelf(c, size) -> dict:
            folders = [{**named(x), "covers": sorted(below(x), key=lambda b: (b not in covered, rank[b]))[:PEEP]} for x in under.get(c["id"], [])]
            held = books[c["id"]]
            return {**named(c), "folders": folders, "books": held[:size], "total": len(held)}
        if inside is None:
            shelves = [shelf(c, SHELF) for c in under.get(None, [])]
            filed = set().union(*books.values())
            loose = [b for b in rank if b not in filed]
            if loose:
                shelves.append({"id": None, "name": "Not in a category", "folders": [], "books": loose[:room], "total": len(loose)})
        else:
            shelves = [shelf(c, room) for c in cats if c["id"] == inside]
        wanted = {b for s in shelves for b in (*s["books"], *(x for f in s["folders"] for x in f["covers"]))}
        return {"shelves": shelves, "books": self.service.ideas.extras(self.lib.rows(wanted))}

    def order(self):
        """Categories that share a shelf, in their new order. The others keep theirs."""
        ids = (request.get_json(silent=True) or {}).get("ids")
        if not isinstance(ids, list) or not all(type(i) is int for i in ids):
            raise QuireError("The request wasn't understood.")
        known = {c["id"] for c in self.lib.categories()}
        ids = [i for i in dict.fromkeys(ids) if i in known]
        kept = [i for i in self.lib.setting("walkin_order") or [] if i in known and i not in ids]
        self.lib.set_setting("walkin_order", kept + ids)
        return {"ok": True}
