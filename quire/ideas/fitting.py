"""The fitting: an eye test for type. The answers become a profile, and books sent for the first time are set that way."""
from __future__ import annotations

import random
import re
from collections import Counter

from flask import request

from ..booktext import BLOCKS, count_words, from_epub
from ..sidecar import letters
from ..util import QuireError, language_tag, local
from . import Idea
from ._pages import HEADINGS, Pages, em

# {what: (name, {choice: in words})}. "" leaves a book as it is.
CHOICES = {
    "lines": ("Space between lines", {"1.2": "Close", "1.45": "Medium", "1.7": "Open"}),
    "margins": ("Side margins", {"0": "Narrow", "7": "Wide"}),
    "paragraphs": ("New paragraphs", {"indent": "Start with an indent", "space": "Have a space above"}),
    "align": ("Right edge", {"justify": "Straight", "left": "Ragged"}),
    "size": ("Text size", {"1": "The size set on your Kindle", "1.12": "A little larger than that"}),
}
STYLES = {
    ("lines", "1.2"): "p { line-height: 1.2em; }", ("lines", "1.45"): "p { line-height: 1.45em; }", ("lines", "1.7"): "p { line-height: 1.7em; }",
    ("margins", "0"): "{ margin-left: 0; margin-right: 0; }", ("margins", "7"): "{ margin-left: 7%; margin-right: 7%; }",
    ("paragraphs", "indent"): "p { text-indent: 1.4em; margin: 0; }", ("paragraphs", "space"): "p { text-indent: 0; margin: 0 0 .8em; }",
    ("align", "justify"): "p { text-align: justify; }", ("align", "left"): "p { text-align: left; }",
    ("size", "1"): "{ font-size: 1em; }", ("size", "1.12"): "{ font-size: 1.12em; }",
}
# One small story, a piece for each pair, so that the test reads like a book.
PAIRS = [
    ("lines", "1.2", "1.45",
        ["The ferry came in at six with its lamps still lit. Marta stood by the rail and watched the harbour turn from grey to blue, one "
         "roof at a time. Nobody was waiting for her. She had written to say Thursday, and it was only Tuesday, and she wanted two days here "
         "before anyone knew."]),
    ("paragraphs", "indent", "space",
        ["The room above the bakery was still to let. It had one window, a table and a bed that sloped.",
         "“You’ll wake at four,” said the baker. “Everybody does. It’s the ovens.”",
         "“I wake at four anyway,” said Marta, and she put her case down on the bed, where it slid slowly to the wall."]),
    ("align", "justify", "left",
        ["Her aunt’s house stood at the top of the town, shuttered on the side that faced the sea. Somebody had painted the door since the "
         "spring. Somebody had also swept the step, and left a blue jug on it with three stalks of lavender, quite fresh. Marta walked past "
         "without slowing, counted to a hundred, and walked back."]),
    ("lines", "1.45", "1.7",
        ["The jug was gone. In its place was a ring of water, drying at the edges, and a key on a loop of string. She looked up at the "
         "shutters and along the empty lane. A gull walked down the middle of the road like a man with an appointment. Then she picked up "
         "the key, because it was cold and heavy and because her own name was on the label."]),
    ("margins", "0", "7",
        ["Inside, the clocks were going. There were eleven of them in the hall, and each one had its own opinion of the time. Marta had "
         "expected dust, and sheets over the chairs. Instead there was a fire laid in the grate, a loaf on the table under a cloth, and two "
         "cups set out beside the pot. One of them had been used."]),
    ("size", "1", "1.12",
        ["She sat down and poured from the pot, which was still warm. Overhead a board creaked, then another, going slowly from the window "
         "to the stairs. “You’re two days early,” said a voice she had last heard at a funeral, and it was laughing. “Good. So am I. Cut the "
         "bread, will you, and I’ll tell you what we’re going to do.”"]),
]
PICK = re.compile(r"choose ([1-6])\s?([AB])\b|^\W*([1-6])\s?([ab])\W*$", re.I)
DONE = "Highlight this line if you’re done and some pairs looked the same to you."
RTL = {"ar", "fa", "he", "iw", "ps", "sd", "ug", "ur", "yi"}   # languages written from right to left
SPECIAL = {"table", "blockquote", "li", "pre", "figure", "figcaption", "aside", "dl", "header", "footer", "nav", "center", "address"}


class Fitting(Idea):
    key, group = "fitting", "While you read"
    label = "The fitting"
    what = ("An eye test for type: Quire sends six pairs of paragraphs, you highlight the ones that are easier to read, and later books are set that "
            "way.")
    off = "Off: every book keeps its own line spacing, margins and paragraphs."
    unproven = "Not yet tried on a real Kindle, whose own spacing, margin and alignment settings may overrule parts of this."

    def routes(self):
        return [("GET", "", self.view), ("PUT", "", self.save), ("POST", "/book", self.make)]

    def profile(self) -> dict[str, str]:
        kept = self.lib.setting("fitting") or {}
        return {k: kept[k] for k in CHOICES if kept.get(k) in CHOICES[k][1]}

    def view(self):
        small = next(iter(self.service.small.of(self.key)), None)
        return {"profile": self.profile(), "state": small.state if small else "", "done": bool(self.lib.setting("fittings", 0)),
                "answered": len(small.data["answers"]) if small else 0,
                "choices": [{"key": k, "label": name, "options": [{"value": v, "label": words} for v, words in found.items()]}
                            for k, (name, found) in CHOICES.items()]}

    def save(self):
        wanted = request.get_json(silent=True)
        if not isinstance(wanted, dict) or any(k not in CHOICES or v and v not in CHOICES[k][1] for k, v in wanted.items()):
            raise QuireError("That way of setting a book isn’t known.")
        self.lib.set_setting("fitting", {**self.profile(), **wanted})
        return self.view()

    # -- the test ---------------------------------------------------------------------------
    def make(self):
        runs = self.lib.setting("fittings", 0) + 1
        title = "The fitting" + (f" {runs}" if runs > 1 else "")  # a new name, so that old highlights can't answer it
        pages = [("", f"<h1>{title}</h1><p class='first'>Six short pieces of a story follow. Each is set in two ways, A and B, one above the "
                      f"other.</p>"
                      "<p>Read both, and highlight the line under the one that’s easier to read. If you can’t see a difference, skip that pair. "
                      "The next time you plug in your Kindle, Quire sets your later books the way you chose.</p>"
                      "<p>Keep the text size, margins and alignment on your Kindle as you like them for reading.</p>")]
        pairs, css = [], ["body { margin: 0; } h2 { margin: 0 0 .5em; } p.pick { text-indent: 0; font-weight: bold; margin: .7em 0 1.6em; "
                          "line-height: 1.2em; }"]
        for n, (what, a, b, story) in enumerate(PAIRS, 1):
            sides = random.sample([a, b], 2)
            body = f"<h2>Pair {n} of {len(PAIRS)}</h2>"
            for name, choice in zip("AB", sides):
                css.append(f"div.set{n}{name} {STYLES[what, choice]}")
                body += (f"<div class='set{n}{name}'>{''.join(f'<p>{p}</p>' for p in story)}</div><p class='pick'>Highlight this line to choose "
                         f"{n}{name}.</p>")
            pages.append((f"Pair {n}", body))
            pairs.append({"what": what, "A": sides[0], "B": sides[1]})
        pages.append(("The end", f"<h2>That’s all</h2><p class='first'>Plug in your Kindle when you like. Marta and the clocks stay here until you "
                                 f"do.</p><p class='pick'>{DONE}</p>"))
        self.service.small.make(self.key, "test", title, pages, {"pairs": pairs, "answers": {}}, css=" ".join(css))
        self.lib.set_setting("fittings", runs)
        return self.service.small.send_now() or {"waiting": True}

    def answered(self, small, answers, sync):
        pairs, chosen = small.data["pairs"], dict(small.data["answers"])
        done, unsure = False, set()
        for a in answers:
            if m := PICK.search(a.text):
                n, side = m.group(1) or m.group(3), (m.group(2) or m.group(4)).upper()
                chosen[n] = pairs[int(n) - 1][side]
            elif letters("done and some pairs") in letters(a.text):
                done = True
            elif a.kind == "highlight":  # the words are the same in both, so they can't say which was meant
                unsure |= {n for n, (_, _, _, story) in enumerate(PAIRS, 1) if letters(a.text) and letters(a.text) in letters("".join(story))}
        unsure = sorted(n for n in unsure if str(n) not in chosen)
        self.service.small.remember(small.id, {**small.data, "answers": chosen})
        if chosen != small.data["answers"]:
            self.lib.set_setting("fitting", {**self.profile(), **self._result(pairs, chosen)})
        if unsure:
            sync.say(f"Both sides of pair {' and '.join(map(str, unsure))} have the same words, so Quire can’t tell which you meant. Highlight the "
                     f"line under your choice.")
        if done or len(chosen) == len(pairs):
            self.service.small.remove(small.id)
            sync.say("Your fitting is done. " + ("Books you send for the first time are set the way you chose." if chosen else
                                                 "You saw no difference, so books stay as they are."))
        elif chosen:
            sync.say(f"Quire has {len(chosen)} of {len(pairs)} answers from your fitting. Books you send for the first time follow those.")

    @staticmethod
    def _result(pairs: list[dict], chosen: dict[str, str]) -> dict[str, str]:
        out, lines = {}, []
        for n, choice in sorted(chosen.items()):
            what = pairs[int(n) - 1]["what"]
            if what == "lines":
                lines.append(choice)
            else:
                out[what] = choice
        if lines:  # two pairs with the middle one in both: when they pull apart, or both choose it, that's the one
            out["lines"] = "1.45" if set(lines) in ({"1.2", "1.7"}, {"1.45"}) else next(c for c in lines if c != "1.45")
        return out

    # -- books --------------------------------------------------------------------------------
    def dress(self, book, text, dressing):
        profile = self.profile()
        if not profile:
            return
        if text.parts != dressing.parts:
            text = from_epub(dressing.book)
        pages = Pages(text, dressing)
        looks, name = pages.looks, lambda el: (local(el).lower(), el.get("class"), el.get("style"))
        words, many, rows = Counter(), Counter(), []
        for part, href in enumerate(dressing.parts):
            for el, shown, _, _ in pages.live(part):
                if local(el).lower() not in BLOCKS - HEADINGS - {"body"} or any(local(a) in ("table", "pre") for a in (el, *el.iterancestors())):
                    continue
                if any(isinstance(c.tag, str) and local(c) in BLOCKS for c in el):
                    continue
                rows.append((href, el, shown))
                if self._plain(looks, href, el):
                    words[name(el)] += count_words(shown)
                    many[name(el)] += 1
        usual = words.most_common(1)[0][0] if words else None
        if usual and words[usual] < 8 * many[usual]:
            usual = None  # short lines all through: a book of poems keeps its shape
        prose = {k for k in words if usual and (k == usual or words[k] >= 8 * many[k])}
        # Marks for the rules in css().
        for href, el, _ in rows:
            marks, k = ["quire-line"], name(el)
            if k in prose and self._plain(looks, href, el):
                marks.append("quire-text")
                before = el.getprevious()
                if k == usual and before is not None and local(before) in ("p", "div") and "".join(before.itertext()).strip():
                    marks.append("quire-next")
                elif k == usual:
                    marks.append("quire-first")
            el.set("class", f"{el.get('class') or ''} {' '.join(marks)}".strip())
        if usual:
            for href in {href for href, _, _ in rows}:
                body = dressing.tree(href).find("body")
                body.set("class", f"{body.get('class') or ''} quire-page".strip())
        rtl = language_tag(book.get("language") or "").lower().partition("-")[0] in RTL
        dressing.styles.append(self.css({**profile, "align": "right"} if rtl and profile.get("align") == "left" else profile))
        dressing.changed = True

    @staticmethod
    def _plain(looks, href, el) -> bool:
        """Whether this is an ordinary paragraph, and not a verse, a letter, something centred or part of a list."""
        if local(el).lower() not in ("p", "div") or any(local(a) in SPECIAL for a in el.iterancestors()) or sum(1 for _ in el.iter("br")) > 1:
            return False
        if looks.align(href, el) in ("center", "right", "end"):
            return False
        said = looks.own(href, el)
        return em(said.get("margin-left", "")) < 1.5 and em(said.get("text-indent", "")) >= 0 and not said.get("white-space", "").startswith("pre")

    @staticmethod
    def css(profile: dict[str, str]) -> str:
        """The last word on the marked paragraphs. Headings, tables, verse and pictures have no marks."""
        out = []
        if v := profile.get("lines"):
            out.append(f".quire-line {{ line-height: {v}em !important; }}")
        if v := profile.get("align"):
            out.append(f".quire-text {{ text-align: {v} !important; }}")
        if (v := profile.get("paragraphs")) == "indent":
            out.append(".quire-next { text-indent: 1.4em !important; margin-top: 0 !important; margin-bottom: 0 !important; }"
                       " .quire-first { text-indent: 0 !important; margin-bottom: 0 !important; }")
        elif v == "space":
            out.append(".quire-text { text-indent: 0 !important; margin-bottom: .8em !important; } .quire-next { margin-top: 0 !important; }")
        if v := profile.get("margins"):
            out.append(f"body.quire-page {{ margin-left: {v}% !important; margin-right: {v}% !important; }}")
        if v := profile.get("size"):
            out.append(f"body.quire-page {{ font-size: {v}em !important; }}")
        return "\n".join(out)
