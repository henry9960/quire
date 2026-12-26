"""The switches in Design options. Every idea is a class in one of the modules here, and its hooks run only while it is on."""
from __future__ import annotations

import importlib
import logging
import pkgutil
import time
from dataclasses import dataclass, field

from ..util import QuireError

log = logging.getLogger("quire")
GROUPS = ("Looks", "Covers and shelves", "While you read", "Finding and choosing", "Looking after your books")


@dataclass
class Sync:
    """What one sync with a Kindle found."""
    service: object
    job: object
    device_id: str
    files: list                                   # DeviceFile, with .book filled in where it's certain
    new: list[dict] = field(default_factory=list)      # new highlights and notes, as rows of `clippings`
    moved: dict[int, tuple] = field(default_factory=dict)  # book: (its place before, its place now), as Library.kindle() gives them
    said: list[str] = field(default_factory=list)

    def say(self, text: str) -> None:
        """One short sentence for the message the person sees after the sync."""
        self.said.append(text)

    def call(self, work, transfer: bool = True):
        """work(device), for reading from or writing to the Kindle itself."""
        return self.service.devices.call(self.device_id, work, transfer=transfer)


class Idea:
    key = ""
    label = ""           # sentence case, a few words
    what = ""            # one sentence: what turning it on does
    off = ""             # "Off: ..." says what happens instead
    group = GROUPS[1]
    default = False
    unproven = ""        # what hasn't been seen working on a real Kindle yet, if anything
    schema = ""          # CREATE TABLE IF NOT EXISTS statements, separated by semicolons
    studies = False      # wants study() called with every book's text
    version = 1          # raise it to have every book studied again

    def __init__(self, service):
        self.service, self.lib = service, service.lib
        if self.schema:
            with self.lib.tx() as db:
                for statement in self.schema.split(";"):
                    if statement.strip():
                        db.execute(statement)

    # -- hooks. Leave out what isn't needed. ------------------------------------------
    def routes(self) -> list[tuple]:
        """(method, rule, function[, True if an assistant may use it]) under /api/ideas/<key>. A function takes the rule's
        values as arguments, uses flask.request, and returns something for JSON, a Job, or a Response."""
        return []

    def turned(self, on: bool) -> None:
        """The switch was just changed."""

    def extra(self, books: list[dict]) -> dict:
        """{book id: anything for JSON} for the covers on screen. The page finds it at book.x[key]. Must be quick."""
        return {}

    def study(self, book_id: int, text) -> None:
        """In the background, once for each book and again if its file changes. `text` is a BookText."""

    def dress(self, book: dict, text, dressing) -> None:
        """Add to a book's first copy for the Kindle. Set dressing.changed, or call new_page, when something was done."""

    def judge(self, book_id: int, percent, furthest, read_at: str) -> tuple:
        """Correct the place a Kindle reports before it's saved."""
        return percent, furthest

    def answered(self, small, answers: list, sync: Sync) -> None:
        """Highlights and notes made in one of this idea's small books."""

    def synced(self, sync: Sync) -> None:
        """After highlights and places are saved, still in the device queue. Small books made here are sent straight after."""

    def sent(self, device_id: str, book: dict, name: str, path) -> None:
        """A book was just copied to a Kindle under this name, from this file."""


class Ideas:
    def __init__(self, service):
        self.service, self.lib = service, service.lib
        self.modules, self.all = [], {}
        for m in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
            try:
                module = importlib.import_module(f"{__name__}.{m.name}")
                made = [c(service) for c in vars(module).values() if isinstance(c, type) and issubclass(c, Idea) and c.key and c.key not in self.all]
            except Exception:  # Quire still has to open, without this one
                log.exception("the idea in %s couldn't start", m.name)
                continue
            self.all |= {i.key: i for i in made}
            self.modules += [m.name] if made else []
        with self.lib.tx() as db:
            db.execute("CREATE TABLE IF NOT EXISTS studied(idea TEXT NOT NULL, book INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE, "
                       "source TEXT NOT NULL, PRIMARY KEY(idea, book))")

    def on(self, key: str) -> bool:
        idea = self.all.get(key)
        return bool(idea) and (self.lib.setting("switches") or {}).get(key, idea.default)

    def active(self) -> list[Idea]:
        chosen = self.lib.setting("switches") or {}
        return [i for i in self.all.values() if chosen.get(i.key, i.default)]

    def turn(self, key: str, on: bool) -> None:
        if key not in self.all:
            raise QuireError("That option doesn't exist.")
        with self.lib.tx():  # both or neither
            self.lib.set_setting("switches", {**(self.lib.setting("switches") or {}), key: on})
            self.all[key].turned(on)
        if on and self.all[key].studies:
            self.service.study()

    def view(self) -> dict:
        chosen = self.lib.setting("switches") or {}
        rows = [{"key": i.key, "label": i.label, "what": i.what, "off": i.off, "group": i.group, "unproven": i.unproven,
                 "on": chosen.get(i.key, i.default)} for i in self.all.values()]
        rows.sort(key=lambda r: GROUPS.index(r["group"]))
        return {"switches": rows, "groups": GROUPS, "modules": self.modules}

    def each(self, hook: str, *args) -> None:
        """Run a hook of every idea that is on. One that fails is noted in the log and never stops the others."""
        from ..jobs import Cancelled
        for idea in self.active():
            began = time.monotonic()
            try:
                getattr(idea, hook)(*args)
            except Cancelled:
                raise
            except Exception:
                log.exception("%s failed in %s", idea.key, hook)
            if time.monotonic() - began > 5:
                log.info("%s took %.0f s in %s", idea.key, time.monotonic() - began, hook)

    def extras(self, books: list[dict]) -> list[dict]:
        shown = {b["id"]: b for b in books}
        for b in books:
            b["x"] = {}
        for idea in self.active():
            try:
                for book_id, value in idea.extra(books).items():
                    if book_id in shown:
                        shown[book_id]["x"][idea.key] = value
            except Exception:
                log.exception("%s failed on the covers", idea.key)
        return books

    def judge(self, book_id: int, percent, furthest, read_at: str) -> tuple:
        for idea in self.active():
            try:
                percent, furthest = idea.judge(book_id, percent, furthest, read_at)
            except Exception:
                log.exception("%s failed on a place", idea.key)
        return percent, furthest

    def dresses(self) -> list[Idea]:
        return [i for i in self.active() if type(i).dress is not Idea.dress]
