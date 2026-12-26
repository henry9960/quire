"""Blind tasting: the openings of a few unread books in one small book, without their names. A highlight picks one."""
from __future__ import annotations

import json
import random
import re
from html import escape

from flask import request

from ..library import now
from ..sidecar import letters
from ..util import QuireError
from . import Idea
from ._openings import opening

NAMES = "ABCDE"
LEAST, MOST = 3, len(NAMES)
PICK = re.compile(r"carry on with ([A-E])\b")
NOTED = re.compile(r"\W*(?:highlight this line to )?(?:carry on with )?([A-E])\W*", re.I)
INTRO = ("<h1>{title}</h1><p class='first'>Here are the openings of {n} books you own and haven’t read. They have letters instead of names, "
         "so there’s only the writing to go by.</p><p>Read as much of each as you like. When one makes you want to keep going, highlight the line "
         "under it. "
         "The next time you plug in your Kindle, Quire tells you which book it is and sends you all of it.</p>")


class Tasting(Idea):
    key, group = "tasting", "Finding and choosing"
    label = "Blind tasting"
    what = ("Can’t decide what’s next? Quire sends the openings of up to five unread books without their names, and you highlight the one to carry "
            "on with.")
    off = "Off: you choose your next book by its title and cover."
    unproven = "Not yet tried on a real Kindle."
    schema = "CREATE TABLE IF NOT EXISTS tastings(small INTEGER PRIMARY KEY, title TEXT NOT NULL, made TEXT NOT NULL, openings TEXT NOT NULL, " \
             "picked TEXT NOT NULL DEFAULT '', shown INTEGER NOT NULL DEFAULT 0, missed TEXT NOT NULL DEFAULT '[]')"

    def routes(self):
        return [("GET", "", self.view), ("POST", "", self.start), ("POST", "/send", lambda: self.service.small.send_now() or {"waiting": True}),
                ("POST", "/<int:small>/show", self.show), ("DELETE", "/<int:small>", self.stop)]

    def _all(self) -> list[dict]:
        return [{**dict(r), "openings": json.loads(r["openings"]), "missed": json.loads(r["missed"])}
                for r in self.lib.db.execute("SELECT * FROM tastings ORDER BY small DESC")]

    # -- making one ----------------------------------------------------------------------
    def start(self):
        ids = (request.get_json(silent=True) or {}).get("ids")
        if ids is not None:
            if not isinstance(ids, list) or not all(type(i) is int for i in ids) or not LEAST <= len(set(ids)) <= MOST:
                raise QuireError(f"Choose {LEAST} to {MOST} books for a tasting.")
            ids = list(dict.fromkeys(ids))
        return self.service.jobs.start("ideas", "tasting", "Finding where the stories start", len(ids or NAMES), lambda job: self._make(job, ids))

    def _unread(self) -> list[int]:
        """Books nobody has begun, one author after another in a random order. Those tasted before come last."""
        had = {o["book"] for t in self._all() for o in t["openings"]}
        found = [r[0] for r in self.lib.db.execute(
            "SELECT id FROM books b WHERE status='' AND NOT EXISTS(SELECT 1 FROM kindle WHERE book=b.id) AND NOT EXISTS(SELECT 1 FROM positions "
            "WHERE book=b.id AND percent>0) "
            "AND EXISTS(SELECT 1 FROM files WHERE book=b.id AND drm=0 AND format NOT IN ('pdf','cbz'))")]
        random.shuffle(found)
        rows, turns = {b["id"]: b for b in self.lib.rows(found)}, {}
        order = []
        for i in found:
            if i in rows:
                who = (rows[i]["authors"] or ["?"])[0].casefold()
                turns[who] = turns.get(who, 0) + 1
                order.append((i in had, turns[who], len(order), i))
        return [row[-1] for row in sorted(order)]

    def _make(self, job, ids: list[int] | None) -> None:
        chosen, missed = [], []
        for i in ids or self._unread()[:60]:
            if len(chosen) == MOST:
                break
            job.step(NAMES[len(chosen)])  # never the title: this is shown while it works
            try:
                book = self.lib.book(i)
                found = opening(self.service.text(i), book["title"], book["authors"])
            except QuireError:
                found = []
            if found:
                chosen.append((book, found))
                job.tick()
            elif ids:
                missed.append(i)
        if len(chosen) < LEAST:
            raise QuireError("Quire couldn’t find the start of the story in enough of these books. Choose others." if ids else
                             "A tasting needs at least three unread books that aren’t PDFs or comics. Add some, or mark books you’d read again as "
                             "not started.")
        random.shuffle(chosen)  # so that the order they were selected in gives nothing away
        runs = self.lib.setting("tastings", 0) + 1
        self.lib.set_setting("tastings", runs)
        title = "Blind tasting" + (f" {runs}" if runs > 1 else "")  # a new name, so that old highlights can't answer it
        pages, openings = [("", INTRO.format(title=title, n=("three", "four", "five")[len(chosen) - LEAST]))], []
        for name, (book, found) in zip(NAMES, chosen):
            body = "".join("<p class='break'>* * *</p>" if kind == "break" else f"<blockquote><p>{escape(t)}</p></blockquote>" if kind == "blockquote"
                           else f"<p>{escape(t)}</p>" for kind, t in found)
            pages.append((name, f"<h1>{name}</h1>{body}<p class='choose'>Highlight this line to carry on with {name}.</p>"))
            first = " ".join(next(t for _, t in found if t).split()[:30])
            openings.append({"name": name, "book": book["id"], "title": book["title"], "authors": book["authors"], "first": first,
                             "letters": letters("".join(t for _, t in found))})
        languages = {(self.lib.book(b["id"])["language"] or "en") for b, _ in chosen}
        small = self.service.small.make(self.key, "tasting", title, pages, language=languages.pop() if len(languages) == 1 else "en",
                                        css="p.choose { margin: 2em 0; text-indent: 0; font-weight: bold; }")
        with self.lib.tx() as db:
            db.execute("INSERT INTO tastings(small,title,made,openings,missed) VALUES(?,?,?,?,?)",
                       (small.id, title, now(), json.dumps(openings), json.dumps(missed)))

    # -- the answer ------------------------------------------------------------------------
    def answered(self, small, answers, sync):
        tasting = next((t for t in self._all() if t["small"] == small.id), None)
        if tasting is None or tasting["picked"]:
            return
        # The line under an opening says it outright. A sentence they liked only counts when no line was highlighted.
        picked = [o for a in sorted(answers, key=lambda a: bool(PICK.search(a.text))) if (o := self._which(tasting["openings"], a))]
        if not picked:
            sync.say(f"Quire couldn’t tell which opening you meant in {small.title}. Highlight the last line under it.")
            return
        o = picked[-1]
        who = f"{o['title']} by {', '.join(o['authors'])}" if o["authors"] else o["title"]
        try:
            book = self.lib.book(o["book"])
        except QuireError:
            sync.say(f"{o['name']} was {who}. It’s no longer in your library, so there’s nothing to send.")
        else:
            if any(f.book == book["id"] for f in sync.files):
                sync.say(f"{o['name']} was {who}. It’s already on your Kindle.")
            else:
                self.service.send(sync.device_id, [book["id"]])
                sync.say(f"{o['name']} was {who}. The whole book is on its way to your Kindle.")
        with self.lib.tx() as db:
            db.execute("UPDATE tastings SET picked=? WHERE small=?", (o["name"], small.id))
        self.service.small.remove(small.id)

    @staticmethod
    def _which(openings: list[dict], answer) -> dict | None:
        """The opening a highlight or a note is about."""
        name = NOTED.fullmatch(answer.text) if answer.kind == "note" else PICK.search(answer.text)
        if name or answer.kind == "note":
            return next((o for o in openings if name and o["name"] == name.group(1).upper()), None)
        words = letters(answer.text)
        if len(words) < 4 or words in letters(re.sub("<[^>]+>", " ", INTRO)):   # a heading's letter, or the first page
            return None
        fits = [o for o in openings if words in o["letters"]]
        if not fits:  # it runs on into the last line, or over a heading that was left out
            fits = [o for o in openings if len(words) >= 20 and (words[:20] in o["letters"] or words[-20:] in o["letters"])]
        return fits[0] if len(fits) == 1 else None

    # -- the page ----------------------------------------------------------------------------
    def view(self):
        """Every tasting, newest first. Titles stay out of it until one was picked or the person asked."""
        out = []
        for t in self._all()[:20]:
            small = self.service.small.get(t["small"])
            told = bool(t["picked"] or t["shown"])
            here = {b["id"] for b in self.lib.rows([o["book"] for o in t["openings"]])} if told else set()
            out.append({"id": t["small"], "title": t["title"], "made": t["made"], "state": small.state if small else "gone", "picked": t["picked"], "told": told,
                        "missed": [b["title"] for b in self.lib.rows(t["missed"])],
                        "openings": [{"name": o["name"], "first": o["first"], **({"title": o["title"], "authors": o["authors"],
                                      "book": o["book"] if o["book"] in here else None} if told else {})} for o in t["openings"]]})
        return {"tastings": out}

    def show(self, small):
        with self.lib.tx() as db:
            db.execute("UPDATE tastings SET shown=1 WHERE small=?", (small,))
        return self.view()

    def stop(self, small):
        if any(t["small"] == small for t in self._all()):
            self.service.small.remove(small)
        return self.view()
