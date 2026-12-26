"""Good places to stop: how long each chapter takes, and the author's own scene breaks as places to stop in the long ones."""
from __future__ import annotations

import re

from flask import request

from ..booktext import from_epub
from ..epub import TocEntry
from ..util import QuireError
from . import Idea
from ._pages import NUMBERED, Pages, is_front

SPEED = 240         # words a minute
LONG = 25           # minutes; a longer chapter gains stops
APART, LEFT = 8, 5  # minutes between two stops, and from the last one to the end of the chapter
SHORT = 3           # minutes; less than this before the first chapter is front matter, whatever it's called
LOOKED_UP = re.compile(r"(end|foot)?notes|index|bibliography|glossary|references|(table of )?contents|credits|copyright.*|further reading", re.I)


def spell(minutes: float) -> str:
    n = max(1, round(minutes))
    return f"{n} min" if n < 60 else f"{n // 60} hr" + (f" {n % 60} min" if n % 60 else "")


def timed(title: str, minutes: float) -> str:
    return f"{title}{' ' if title[-1:] in '.?!:…' else ', '}{spell(minutes)}"


class Stops(Idea):
    key, group = "stops", "While you read"
    label = "Good places to stop"
    what = "The Kindle’s contents say how long each chapter takes, and long chapters gain stops at the author’s own scene breaks."
    off = "Off: the contents are as the book has them."
    unproven = "Not yet tried on a real Kindle."

    def routes(self):
        return [("GET", "", self.view), ("PUT", "", self.save)]

    def view(self):
        return {"speed": self.lib.setting("stops_speed", SPEED), "usual": SPEED, "long": LONG}

    def save(self):
        speed = (request.get_json(silent=True) or {}).get("speed")
        if type(speed) is not int or not 80 <= speed <= 800:
            raise QuireError("Choose between 80 and 800 words a minute.")
        self.lib.set_setting("stops_speed", speed)
        return self.view()

    def dress(self, book, text, dressing):
        if text.parts != dressing.parts:  # it was read from another file than the one being sent
            text = from_epub(dressing.book)
        if not text.passages:
            return
        pages, end, speed = Pages(text, dressing), len(text.passages), self.view()["speed"]
        minutes = lambda a, b: (text.words_before[b] - text.words_before[a]) / speed  # noqa: E731
        rows = []  # (first passage, depth, entry)

        def walk(entries, depth):
            for e in entries:
                start = pages.start(e.href, e.fragment)
                if start is not None:
                    rows.append((start, depth, e))
                walk(e.children, depth + 1)
        walk(dressing.toc, 0)
        if not rows:  # no contents at all: the stops still help
            dressing.toc.append(TocEntry(book["title"], dressing.parts[text.passages[0].part]))
            rows.append((0, 0, dressing.toc[-1]))
        rows.sort(key=lambda r: r[0])
        took = [minutes(a, next((r[0] for r in rows[i + 1:] if r[0] > a and r[1] <= depth), end)) for i, (a, depth, _) in enumerate(rows)]
        names = [e.title for _, _, e in rows]
        first = next((a for (a, _, _), m, name in zip(rows, took, names)
                      if not is_front(name) and (m >= SHORT or NUMBERED.fullmatch(name.strip()))), 0)
        starts = sorted({r[0] for r in rows})
        for a, b in zip(starts, [*starts[1:], end]):
            here = [i for i, r in enumerate(rows) if r[0] == a]
            # The Kindle's list joins lines that lead to the same place, as "Part one: The well". The time goes on the last one it keeps.
            joined, last = names[here[0]], here[0]
            for i in here[1:]:
                if names[i] != joined and ": " not in joined:
                    joined, last = f"{joined}: {names[i]}", i
            entry, name, long = rows[last][2], names[last], took[last]
            if LOOKED_UP.fullmatch(name.strip()) or long < SHORT and (a < first or is_front(name)) or round(long) < 1:
                continue
            for i in here:
                if names[i] == name:  # the same line twice stays the same
                    rows[i][2].title = timed(name, long)
            dressing.changed = True
            if minutes(a, b) > LONG:
                self._stops(pages, entry, a, b, minutes)

    @staticmethod
    def _stops(pages, entry, a, b, minutes):
        """Add stops between passage a and b under a contents line. They only have numbers: the words that follow could give something away."""
        text, dressing = pages.text, pages.dressing
        found = {}
        for part in range(text.passages[a].part, text.passages[b - 1].part + 1):
            found |= pages.breaks(part)
        chosen, last = [], a
        for n in sorted(found):
            if a < n < b and minutes(last, n) >= APART and minutes(n, b) >= LEFT:
                chosen.append(n)
                last = n
        lines = []
        for i, n in enumerate(chosen, 1):
            if not found[n].get("id"):
                found[n].set("id", f"quire-stop-{n}")
            then = minutes(n, chosen[i] if i < len(chosen) else b)
            lines.append(TocEntry(f"Stop {i}, then {spell(then)}", dressing.parts[text.passages[n].part], found[n].get("id")))
        entry.children[:0] = lines
