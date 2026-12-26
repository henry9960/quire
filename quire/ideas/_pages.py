"""What several ideas need to know about a book's pages: which parts aren't the story, how its paragraphs look, and where its scenes break."""
from __future__ import annotations

import bisect
import re
from collections import Counter

from ..booktext import BLOCKS, BookText, blocks, count_words
from ..epub import resolve_href
from ..kf8 import decode_css, drop_comments, for_media
from ..util import QuireError, local

HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
# Contents lines that aren't the book itself.
FRONT = re.compile(
    r"(the )?(front |inside |back )?cover( page)?|(half[ -]?)?title( ?page)?|(table of )?contents|copyright.*|dedications?|epigraphs?|imprint"
    r"|colophon|foreword.*|prefaces?( to .*)?|introduction( (by|to) .*)?"
    r"|(translator|editor|publisher|author|transcriber)[’']?s?[’']? (note|preface|introduction|foreword)s?"
    r"|(a )?notes? (on|from|to|about) .*|acknowledge?ments?|about (the|this) .*|also (by|available|from) .*|(other )?(books|titles|works) by .*"
    r"|by the same author|(advance )?praise( for .*)?|reviews|(list of )?(illustrations|figures|maps|tables|plates|characters)|maps?"
    r"|(dramatis person(ae|æ)|cast of characters)|notes|endnotes|footnotes|index|bibliography|glossary|references|further reading|credits"
    r"|permissions( acknowledg.*)?|newsletter.*|(the )?(full )?project gutenberg.*|landmarks|start|unnamed|untitled", re.I)
NUMBERED = re.compile(r"(chapter|part|book|act|scene|letter|canto|stave|kapitel|chapitre|cap[ií]tulo|capitolo)\b.*|prologue.*|[\divxlc]+\b.*"
                      r"|(one|two|three|four|five|six|seven|eight|nine|ten)\b.*", re.I)
ORNAMENT = re.compile(r"(?=.*[^\s.…])[\s*⁂†‡§#~•·∙◆◇■□●○★☆❖❦❧☙✻✽✢✦✥✤⸻―–—\-=_+°.…]{1,40}|\W*o0o\W*", re.I)
BREAK_NAME = re.compile(r"(scene|section|space|line|text|para)[-_ ]?(break|space|above|before)|^(break|sb|spaced?|ornament)$|asterism|ornament"
                        r"|fleuron|separator|divider|flourish", re.I)


def is_front(title: str) -> bool:
    return bool(FRONT.fullmatch(title.strip(" .:")))


def em(value: str) -> float:
    """A length in ems, near enough to compare two of them."""
    m = re.match(r"(-?[\d.]+)\s*(em|rem|px|pt|%|ex)?", (value or "").strip())
    try:
        return float(m.group(1)) * {"px": 1 / 16, "pt": 1 / 12, "%": .3, "ex": .5}.get(m.group(2) or "", 1) if m else 0.0
    except ValueError:
        return 0.0


class Looks:
    """What a book's own styles say about an element. Only plain rules are read: p, .name and p.name."""

    def __init__(self, dressing):
        self.dressing, self._sheets, self._pages, self._found = dressing, {}, {}, {}

    def _rules(self, css: str) -> list[tuple[str, dict]]:
        out = []
        for names, body in re.findall(r"([^{}]+)\{([^{}]*)\}", drop_comments(css)):
            said = self._said(body)
            out += [(n.strip().lower(), said) for n in names.split(",") if said and re.fullmatch(r"\s*[\w-]*(\.[\w-]+)?\s*", n)]
        return out

    @staticmethod
    def _said(body: str) -> dict:
        said = {}
        for line in body.split(";"):
            name, _, value = line.partition(":")
            name, value = name.strip().lower(), value.replace("!important", "").strip().lower()
            if name == "margin" and value.split():
                v = value.split()
                v = {1: v * 4, 2: v * 2, 3: v + v[1:2]}.get(len(v), v[:4])
                said |= dict(zip(("margin-top", "margin-right", "margin-bottom", "margin-left"), v))
            elif name in ("margin-top", "margin-bottom", "margin-left", "text-align", "text-indent", "white-space"):
                said[name] = value
        return said

    def _page(self, href: str) -> dict:
        """{selector: what it says} for a page, later rules over earlier ones."""
        if href not in self._pages:
            rules, key = {}, []
            for el in self.dressing.peek(href).find("head"):
                if local(el) == "link":
                    path = self.dressing.book.real_name(resolve_href(href, el.get("href") or "")[0] or "")
                    if path and path not in self._sheets:
                        try:
                            self._sheets[path] = self._rules(for_media(decode_css(self.dressing.book.read(path)), el.get("media")))
                        except (KeyError, QuireError):
                            self._sheets[path] = []
                    found = self._sheets.get(path, [])
                    key.append(path)
                elif local(el) == "style":
                    found = self._rules("".join(el.itertext()))
                    key.append(href)
                else:
                    continue
                for name, said in found:
                    rules[name] = {**rules.get(name, {}), **said}
            self._pages[href] = (tuple(key), rules)
        return self._pages[href]

    def own(self, href: str, el) -> dict:
        """What is said about this element itself."""
        key, rules = self._page(href)
        tag, names, style = local(el).lower(), (el.get("class") or "").lower(), el.get("style") or ""
        ident = (key, tag, names, style, el.get("align"))
        if ident not in self._found:
            said = dict(rules.get(tag, {}))
            for n in names.split():
                said |= rules.get(f".{n}", {})
            for n in names.split():
                said |= rules.get(f"{tag}.{n}", {})
            if el.get("align"):
                said["text-align"] = el.get("align").lower()
            self._found[ident] = said | self._said(style)
        return self._found[ident]

    def align(self, href: str, el) -> str:
        """How its lines are set, which it may have from what is around it."""
        while el is not None and isinstance(el.tag, str):
            if local(el).lower() == "center":
                return "center"
            if found := self.own(href, el).get("text-align", "").replace("inherit", ""):
                return found
            el = el.getparent()
        return ""


class Pages:
    """The passages of a book side by side with the elements of the copy that is being dressed."""

    def __init__(self, text: BookText, dressing):
        self.text, self.dressing, self.looks = text, dressing, Looks(dressing)
        self.parts = [p.part for p in text.passages]
        self._live: dict[int, list] = {}

    def first(self, part: int) -> int:
        return bisect.bisect_left(self.parts, part)

    def live(self, part: int) -> list[tuple]:
        """[(element, text, ids, passage number or None)] of a page. Another idea may have changed it already, so texts are compared."""
        if part not in self._live:
            try:
                found = blocks(self.dressing.tree(self.dressing.parts[part]))
            except (KeyError, IndexError, QuireError):
                found = []
            at, end, out = self.first(part), self.first(part + 1), []
            for el, shown, ids in found:
                near = [(i, self.text.passages[i].text) for i in range(at, min(end, at + 40))]
                n = next((i for i, was in near if was == shown), None)
                n = next((i for i, was in near if len(was) > 20 and shown.startswith(was)), None) if n is None else n
                out.append((el, shown, ids, n))
                at = at if n is None else n + 1
            self._live[part] = out
        return self._live[part]

    def start(self, href: str, fragment: str) -> int | None:
        """The passage a contents line leads to."""
        try:
            part = self.dressing.parts.index(href)
        except ValueError:
            return None
        if fragment:
            found = next((n for _, _, ids, n in self.live(part) if fragment in ids and n is not None), None)
            if found is not None:
                return found
        n = self.first(part)
        return n if n < len(self.text.passages) else None

    def breaks(self, part: int) -> dict[int, object]:
        """{passage: its element} for every passage that begins a new scene, by the marks the author left."""
        live, href = self.live(part), self.dressing.parts[part]
        if not live:
            return {}
        out, first_of, repeats = {}, {}, set()
        for i, (el, *_) in enumerate(live):
            if el in first_of:
                repeats.add(el)
            first_of.setdefault(el, i)

        def begin(i):
            if i < len(live):
                el, shown, _, n = live[i]
                if n is not None and local(el).lower() not in HEADINGS | {"body"} and first_of[el] == i and not ORNAMENT.fullmatch(shown):
                    out[n] = el
        for i, (_, shown, _, _) in enumerate(live):
            if ORNAMENT.fullmatch(shown):
                begin(i + 1)
        # Rules, and paragraphs left empty, unless the book has one between all its paragraphs.
        waiting, empty = False, []
        for el in self.dressing.tree(href).iter():
            name = local(el).lower() if isinstance(el.tag, str) else ""
            if el in first_of:
                if waiting:
                    begin(first_of[el])
                elif empty:
                    empty[-1][1] = empty[-1][1] or first_of[el]
                waiting = False
            elif name == "hr":
                waiting = True
            elif name in ("p", "div") and not "".join(el.itertext()).strip() and not any(local(c) in BLOCKS for c in el if isinstance(c.tag, str)):
                said = " ".join([el.get("class") or "", *(i.get(k) or "" for i in el.iter("img") for k in ("class", "alt", "src"))])
                if BREAK_NAME.search(said):
                    waiting = True
                elif el.find(".//img") is None and (not empty or empty[-1][1]):
                    empty.append([el, 0])
        if len(empty) <= .1 * len(live):
            for _, i in empty:
                if i:
                    begin(i)
        # A paragraph with more room above it than the rest.
        key = lambda el: (local(el), el.get("class"), el.get("style"))  # noqa: E731
        words, many = Counter(), Counter()
        for el, shown, _, _ in live:
            if local(el).lower() in ("p", "div"):
                words[key(el)] += count_words(shown)
                many[key(el)] += 1
        if words:
            usual = words.most_common(1)[0][0]
            normal = self.looks.own(href, next(el for el, *_ in live if key(el) == usual))
            room = lambda said, side: em(said.get(f"margin-{side}", ""))  # noqa: E731
            for i in range(1, len(live) - 1):
                el, k = live[i][0], key(live[i][0])
                if k == usual or k not in many or many[k] > max(3, .1 * len(live)):
                    continue
                if key(live[i + 1][0]) != usual or local(live[i - 1][0]).lower() in HEADINGS:
                    continue
                said = self.looks.own(href, el)
                if BREAK_NAME.search(el.get("class") or "") or (
                        room(said, "top") >= room(normal, "top") + .8 and room(said, "bottom") <= room(normal, "bottom") + .5
                        and abs(room(said, "left") - room(normal, "left")) < .5 and self.looks.align(href, el) not in ("center", "right")):
                    begin(i)
        return out
