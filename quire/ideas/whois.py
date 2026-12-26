"""Who's this again?: a name that comes back after a long time leads to the sentences that brought that person in."""
from __future__ import annotations

from html import escape

from . import Idea
from ._margin import Margin, where
from ._names import Cast

MOST = 400  # notes in one book


class WhoIs(Idea):
    key, group = "whois", "While you read"
    label = "Who's this again?"
    what = "On your Kindle, when someone in a book comes back after a long time, their name opens the sentences that first introduced them."
    switch = default = True
    off = "Off: books go to your Kindle without these notes."
    unproven = "Not yet tried on a real Kindle."

    def dress(self, book, text, dressing):
        margin = Margin(dressing, text, self.key, "Notes on names")
        if not margin.fits:
            return
        cast, before = Cast(text), text.words_before
        gap = min(8000, max(1200, text.words // 12))  # about half an hour of reading, and less in a short book
        people, known, last = {}, set(), {}
        for m in cast.mentions:
            if m.form not in known:
                known.add(m.form)
                people = cast.people((m.n, m.start + 1))
            person = people.get(m.form)
            seen = [last[f] for f in person or () if f in last]
            if seen and before[m.n] - before[max(seen)] >= gap and len(margin.notes) < MOST:
                name = text.passages[m.n].text[m.start:m.end]
                # When the name can't carry a link here, the next one still counts as the first.
                if not margin.add(m.n, m.start, m.end, name, self.note(text, cast.introduced(person, m.at))):
                    continue
            last[m.form] = m.n
        margin.finish("Each of these opens from a name in the book and quotes only what comes before that place. Later notes quote later pages.",
                      "a.quire-whois { color: inherit !important; text-decoration: none !important; border: 0 !important; }")

    @staticmethod
    def note(text, sentences) -> str:
        out, source = [], None
        for n, said in sentences:
            if where(text, n) != source:
                source = where(text, n)
                out.append(f"<i>{escape(source)}:</i>")
            out.append(escape(said))
        return "<br/>".join(out)
