"""The people named in a book, and its sentences. It works from capital letters, so a script without them has no names here.

A name that is missed costs nothing. A wrong one, or two people taken for one, misleads the reader, so anything uncertain
is left out. What is known about a person counts only from the place in the book where it's said: that Miss Pell and Anna
are the same woman may be the whole plot.
"""
from __future__ import annotations

import bisect
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from ._pages import is_front

_UPPER = "".join(c for c in map(chr, range(0x41, 0x2000)) if c.isupper() and c.isalpha())
_CLOSE = "\"'”’»«)\\]」』）"
_TITLES = {
    "m": "mr mister sir lord uncle father brother king prince duke baron herr signor señor monsieur господин",
    "f": "mrs miss ms madam madame mme mademoiselle mlle lady dame aunt auntie mother sister queen princess duchess countess baroness frau fräulein "
         "signora signorina señora señorita missus госпожа",
    "": "dr doctor prof professor captain capt colonel col major sergeant sgt lieutenant lt general "
        "inspector detective constable reverend rev count cousin nurse",
}
_SAME = {"mister": "mr", "missus": "mrs", "doctor": "dr", "professor": "prof", "captain": "capt", "colonel": "col", "sergeant": "sgt",
         "lieutenant": "lt", "reverend": "rev", "madame": "mme", "mademoiselle": "mlle", "auntie": "aunt"}
TITLES = {w: g for g, words in _TITLES.items() for w in words.split()}
# These go with a first name.
FAMILY = {"uncle", "aunt", "auntie", "father", "mother", "brother", "sister", "sir", "lady", "king", "queen", "prince", "princess", "cousin"}
_SHORT = set("mr mrs ms dr prof capt col sgt lt rev st ste mme mlle messrs jr sr vs etc no vol fig ch pp cf e.g i.e approx".split())
# Capitalised for other reasons, in English above all.
_NEVER = set("""
 a an the this that these those he she it they we you i his her hers their theirs its my mine your yours our ours him them us me who whom
 whose what which where when why how and but or nor so yet if then than as at by in on of to for from with without into onto over under
 after before until since while although though because no not yes oh ah well now here there never always perhaps maybe once again still
 just only even all both each every some any many most much more such other another one two three four five six seven eight nine ten first
 second third last next nobody nothing everybody everyone everything somebody someone something anybody anyone anything neither either is
 are was were be been do does did have has had can could will would shall should may might must let go come look see please thank thanks
 good dear sorry hello goodbye monday tuesday wednesday thursday friday saturday sunday january february march april june july august
 september october november december christmas easter god bible lord english french german british american chinese japanese russian italian
 spanish greek latin irish scottish welsh dutch european indian african chapter part book volume prologue epilogue contents introduction
 appendix note notes north south east west northern southern eastern western new old great internet tv ok okay
""".split())
_SHORTENED = {"i", "it", "he", "she", "that", "there", "we", "you", "they", "what", "don"}   # I'm, don't
_PLACE = set("""
 street road avenue lane square place park bridge river lake mount mountain hill hills house hall station hotel café cafe church college
 school university island islands bay sea ocean county city town village court room club company inn palace castle tower museum library
 street gate harbour harbor quay port beach valley wood woods forest hospital office ministry department society army navy theatre theater
 market farm north south east west war day night
""".split())
_VERBS = """
 said says asked asks told replied answered whispered shouted cried called laughed laughs smiled smiles nodded nods shrugged sighed grinned
 frowned looked looks thought thinks knew knows felt wanted wants went came comes walked ran sat sits stood stands turned took gave held
 kept keeps put made opened closed left lived loved hated remembered forgot wondered decided agreed added began stopped waited leaned shook
 lifted raised reached pulled pushed picked read wrote sang wept slept woke drank ate wore spoke stared glanced watched listened heard saw
 murmured muttered insisted explained counted lit climbed dit demanda répondit sagte fragte antwortete dijo preguntó respondió disse chiese
 rispose perguntou respondeu zei vroeg antwoordde сказал сказала спросил спросила ответил ответила
""".split()
_SAID = "|".join(_VERBS)
_AFTER = re.compile(rf"(?:\s+(?:[^\W\d_]+ly\s+|had\s+|has\s+|who\s+|also\s+|never\s+|only\s+|just\s+)?(?:{_SAID})\b)|['’]s\s+(?:\w+\s+)?(?:eyes?|face|hands?|"
                    r"voice|mother|father|wife|husband|son|daughter|brother|sister|hair|head|arms?|mouth|shoulders?|lips|smile|room|coat|friend)\b"
                    r"|,\s+who\b|\s+himself\b|\s+herself\b", re.I)
_BEFORE = re.compile(rf"\b(?:{_SAID}|with|beside|named|called|Dear)\s+$", re.I)
_IN = re.compile(r"\b(?:in|at|near|into|towards?|through|across|outside|inside|around|leaving|reached|visit|visited|en|dans|à|nach|aus)\s+$", re.I)
_THE = re.compile(r"\b(?:the|an|der|die|das|den|dem|des|ein|eine|einen|einem|einer|le|la|les|un|une|el|los|las|il|lo|gli|het"
                  r"|this|that|every|each)\s+$", re.I)
_TOKEN = re.compile(rf"(?<![\w'’])(?:(?:Van|Von|De|Du|La|Le)(?: (?:der|den|la))? )?[{_UPPER}][^\W\d_]*(?:['’\-][^\W\d_]+)*")
_LOWER = re.compile(r"[^\W\d_]+(?:['’\-][^\W\d_]+)*")
_JOIN = re.compile(r" (?:de|de la|du|von|van|van der|van den|den|der|da|di|del|della|la|le|bin|ibn|al|y) |\.? ")
_ENDING = re.compile(r"(?:['’]s|['’])$|-(?:san|sama|kun|chan|sensei|senpai)$", re.I)
_BREAK = re.compile(rf"([.!?…]+[{_CLOSE}]*)\s+(?=[\"'“‘«»„(\[¿¡—–\-]*[{_UPPER}\d])|[。！？]+[」』”’）]*")
_TAG = re.compile(rf"^(?:\S+\s+){{0,3}}?(?:{_SAID})\b|^(?:{_SAID})\b", re.I)


# -- sentences ---------------------------------------------------------------------------------------
def sentences(text: str) -> list[tuple[int, int]]:
    """Where each sentence of a paragraph starts and ends. "Who?" asked Anna. stays in one piece."""
    out, start = [], 0
    for m in _BREAK.finditer(text):
        end = m.end(1) if m.group(1) else m.end()
        mark = m.group(1) or ""
        if mark == ".":
            word = re.search(r"([\w.]+)\.$", text[max(start, end - 12):end])
            if word and (word.group(1).lower() in _SHORT or len(word.group(1)) == 1 and word.group(1).isupper() and word.group(1) != "I"):
                continue
        if mark[-1:] in tuple("\"'”’»") and _TAG.match(text[m.end():m.end() + 80]):
            continue
        if text[start:end].strip():
            out.append((start, end))
        start = m.end()
    if text[start:].strip():
        out.append((start, len(text)))
    return out


def sentence_at(text: str, at: int) -> tuple[int, int]:
    """The sentence this letter of a paragraph is in."""
    return next((s for s in sentences(text) if at < s[1]), (0, len(text)))


def clip(text: str, at: int = 0, most: int = 320) -> str:
    """No more than about `most` letters of a sentence, around `at`, cut between words."""
    if len(text) <= most:
        return text.strip()
    start = max(0, min(at - most // 3, len(text) - most))
    end = start + most
    if start:
        start = next((i + 1 for i in range(start, min(start + 30, len(text))) if text[i] == " "), start)
    if end < len(text):
        end = next((i for i in range(end, max(end - 30, start), -1) if text[i] == " "), end)
    return ("… " if start else "") + text[start:end].strip() + (" …" if end < len(text) else "")


# -- people ------------------------------------------------------------------------------------------
def title_before(text: str, at: int) -> str:
    """The title in front of a name, as Form.title has it, or ""."""
    word = re.search(r"(\w+)\.?\s+$", text[:at])
    word = word.group(1).lower() if word else ""
    return _SAME.get(word, word) if word in TITLES else ""


@dataclass(frozen=True)
class Form:
    """One way of naming someone: a title or none, and the names themselves."""
    title: str
    names: tuple[str, ...]


@dataclass
class Mention:
    n: int        # the passage
    start: int    # letters into it
    end: int
    form: Form

    @property
    def at(self) -> tuple[int, int]:
        return self.n, self.start


@dataclass
class _Run:
    n: int
    start: int
    end: int
    title: str
    names: list[str]
    spots: list[tuple[int, int]]
    opens: bool   # it begins a sentence, where any word has a capital


class Cast:
    """Everyone named in a BookText. `mentions` is in reading order."""

    def __init__(self, text):
        self.text = text
        self.mentions: list[Mention] = []
        self.of: dict[Form, list[int]] = defaultdict(list)   # which mentions use this form
        self.titled: dict[Form, str] = {}                    # how it was printed the first time
        runs = self._runs()
        for run in self._people(runs) if runs else ():
            form = Form(run.title, tuple(run.names))
            self.of[form].append(len(self.mentions))
            m = Mention(run.n, run.start, run.end, form)
            self.titled.setdefault(form, text.passages[run.n].text[run.start:run.end])
            self.mentions.append(m)
        self._at = [m.at for m in self.mentions]

    def _runs(self) -> list[_Run]:
        out = []
        # Publishers and people who are thanked aren't in the story.
        aside = {n for c in self.text.chapters if is_front(c.title) for n in range(c.start, self.text.chapter_end(c))}
        first = self.text.chapters[0].start if self.text.chapters else 0
        aside |= set(range(first)) if first < len(self.text.passages) / 20 else set()   # the title page
        for n, p in enumerate(self.text.passages):
            if n in aside or p.kind[0] == "h" and p.kind[1:].isdigit():
                continue
            text, run = p.text, None
            for m in _TOKEN.finditer(text):
                token, (start, end) = m.group(), m.span()
                while cut := _ENDING.search(token):
                    token, end = token[:cut.start()], start + cut.start()
                bare = token.lower()
                title = bare in TITLES
                if text[max(0, start - 4):start].strip().lower() in ("st.", "st", "ste."):   # St Mary's Church
                    run = None
                    continue
                if not title and (bare in _NEVER or re.split("['’]", bare)[0] in _SHORTENED
                                  or len(token) > 2 and token[:2].isupper() or len(token) == 2 and token.isupper() or bare.endswith("ish")):
                    run = None
                    continue
                join = text[run.end:start] if run else ""
                # A full stop inside a name only follows a title or an initial.
                joined = run and _JOIN.fullmatch(join) and (
                    "." not in join or (len(run.names[-1]) == 1 if run.names else text[run.start:run.end].lower() in _SHORT))
                if joined and not (title and run.names):
                    if title:
                        run.title = _SAME.get(bare, bare)
                    else:
                        run.names.append(token)
                        run.spots.append((start, end))
                    run.end = end
                    continue
                before = text[max(0, start - 2):start].rstrip()
                opens = not before or not (before[-1].isalnum() or before[-1] in ",;)")
                run = _Run(n, start, end, _SAME.get(bare, bare) if title else "", [] if title else [token], [] if title else [(start, end)], opens)
                out.append(run)
        return [r for r in out if r.names]

    def _people(self, runs: list[_Run]) -> list[_Run]:
        capitals = {name.lower() for r in runs for name in r.names}
        low: Counter = Counter()
        for p in self.text.passages:
            low.update(w for w in _LOWER.findall(p.text) if w in capitals)
        plain = Counter((r.title, r.names[0]) for r in runs if r.title and len(r.names) == 1)
        for r in runs:  # "for Ms Pell Anna felt" has two people in it
            if len(r.names) > 1 and plain[r.title, r.names[0]] > 2:
                del r.names[1:], r.spots[1:]
                r.end = r.spots[0][1]
        inside = Counter(tuple(r.names) for r in runs if not r.opens)
        single = Counter(name for names, k in inside.items() for name in names for _ in range(k))
        rare = lambda name: low[name.lower()] <= single[name] / 4  # noqa: E731
        alone = Counter(r.names[0] for r in runs if len(r.names) == 1 and not r.title)
        acts = {r.names[0] for r in runs if len(r.names) == 1 and _AFTER.match(self.text.passages[r.n].text, r.end)}
        # A word seen only here, before a name known by itself, is just how the sentence starts.
        starts = lambda names: not single[names[0]] and names[0] not in acts and len(names) == 2 and alone[names[1]] > 1  # noqa: E731
        for r in runs:  # "Perhaps Anna" at the start of a sentence is Anna
            while r.opens and not r.title and len(r.names) > 1 and tuple(r.names) not in inside and (not rare(r.names[0]) or starts(r.names)):
                r.names.pop(0)
                r.spots.pop(0)
                r.start = r.spots[0][0]
        seen, signs, places, things = (Counter() for _ in range(4))
        for r in runs:
            text, names = self.text.passages[r.n].text, tuple(r.names)
            before = text[max(0, r.start - 14):r.start]
            seen[names] += 1
            signs[names] += bool(r.title or _AFTER.match(text, r.end) or _BEFORE.search(before))
            places[names] += not r.title and bool(_IN.search(before))
            things[names] += not r.title and bool(_THE.search(before))
        titled = {tuple(r.names) for r in runs if r.title}
        strict = sum(signs.values()) >= 3   # else it's a language whose words for "said" aren't known here

        def likely(names) -> bool:
            if things[names] > seen[names] * .3 or places[names] > max(seen[names] * .3, signs[names]):
                return False
            return signs[names] >= 1 and (seen[names] < 12 or signs[names] >= seen[names] * .03) if strict else inside[names] >= 4
        good = {names for names in seen if len(names) == 1 and len(names[0]) > 1 and rare(names[0]) and likely(names)
                and (inside[names] or signs[names] > 1)}
        known = {n for names in good | titled for n in names}
        for names in seen:
            if len(names) > 1 and names not in titled and len(names) < 5 and not all(low[n.lower()] for n in names):
                if (likely(names) or known & set(names) and not places[names]) and (names[-1].lower() not in _PLACE or names[0] in known):
                    good.add(names)
        good |= {names for names in titled if len(names) > 1}
        known |= {n for names in good for n in names}
        good |= {names for names in seen if len(names) == 1 and len(names[0]) > 1 and names[0] in known and rare(names[0])
                 and things[names] <= seen[names] * .3}
        return [r for r in runs if r.title or tuple(r.names) in good]

    # -- who is who, as far as the book has said by a certain place -----------------------------------
    def before(self, at: tuple[int, int]) -> int:
        """How many mentions come before this place."""
        return bisect.bisect_left(self._at, at)

    def people(self, at: tuple[int, int]) -> dict[Form, tuple[Form, ...]]:
        """{form: every form that means the same person}, from what comes before this place. Names that could be two people are left out."""
        forms = [f for f, used in self.of.items() if self._at[used[0]] < at]
        groups: list[list[Form]] = []
        full: dict[tuple, list[Form]] = {}
        for f in forms:                                        # Anna Pell, Miss Anna Pell, Anna Maria Pell
            if len(f.names) > 1:
                key = f.names[0], f.names[-1]
                if key not in full:
                    groups.append(full.setdefault(key, []))
                full[key].append(f)
        by_last, by_first, titles = defaultdict(list), defaultdict(list), defaultdict(set)
        for (first, last), group in full.items():
            by_first[first].append(group)
            by_last[last].append(group)
        for f in forms:
            if f.title:
                titles[f.names[-1]].add(f.title)
        lone: dict[str, list] = defaultdict(list)
        for f in forms:                                        # Miss Pell, Aunt Anna
            if f.title and len(f.names) == 1:
                name = f.names[0]
                near = by_first[name] if f.title in FAMILY else by_last[name]
                if len(by_first[name]) == 1 and not by_last[name]:   # Miss Anna, and only one Anna
                    by_first[name][0].append(f)
                    continue
                # Only when the title and the whole name have stood together. Mr Pell may be Tom Pell's father.
                if len(near) == 1 and len(titles[name]) == 1 and any(g.title == f.title for g in near[0]):
                    near[0].append(f)
                    continue
                groups.append([f])
                lone[name].append(groups[-1])
        for f in forms:                                        # Anna, Pell
            if not f.title and len(f.names) == 1:
                name = f.names[0]
                near = {id(g): g for g in (*by_first[name], *by_last[name], *lone[name])}
                if not near:
                    groups.append([f])
                elif len(near) == 1:
                    next(iter(near.values())).append(f)
        return {f: tuple(g) for g in groups for f in g}

    def met(self, person: tuple[Form, ...], at: tuple[int, int]) -> list[Mention]:
        """Every mention of someone before this place."""
        return [self.mentions[i] for i in sorted(i for f in person for i in self.of[f] if self._at[i] < at)]

    def named(self, person: tuple[Form, ...]) -> str:
        """The fullest way they've been named."""
        best = max(person, key=lambda f: (len(f.names), bool(f.title), len(self.of[f])))
        return self.titled[best]

    def introduced(self, person: tuple[Form, ...], at: tuple[int, int], most: int = 3) -> list[tuple[int, str]]:
        """[(passage, sentence)]: how the book brought someone in, from before this place only."""
        rows, taken = [], set()
        for m in self.met(person, at)[:10]:
            text = self.text.passages[m.n].text
            start, end = sentence_at(text, m.start)
            if (m.n < at[0] or end <= at[1]) and text[start:end] not in taken:
                taken.add(text[start:end])
                rows.append((m, text, start, end))
        # "Letter, Mina to Lucy" says nothing about either of them.
        full = [r for r in rows if sum(w.islower() for w in _LOWER.findall(r[1][r[2]:r[3]])) > 2] or rows
        if most == 1:   # the one that tells most, if one of the first few does
            full = [r for r in full[:5] if _TELLS.search(r[1][r[0].end:r[3]])][:1] or full
        out, until = [], (-1, 0)
        for i, (m, text, start, end) in enumerate(full):
            if (m.n, start) < until or out and not _TELLS.search(text[m.end:end]) and (i > 3 or sum(len(s) for _, s in out) > 90):
                continue
            if end - start < 45:  # "This was Anna." says more with the sentence after it
                after = next((s for s in sentences(text) if s[0] >= end), None)
                if after and after[1] - start < 260 and (m.n < at[0] or after[1] <= at[1]):
                    end = after[1]
            until = m.n, end
            out.append((m.n, clip(text[start:end], m.start - start)))
            if len(out) == most:
                break
        return out


# Words that tell what someone is: "Anna, the keeper's daughter", "Anna was a".
_TELLS = re.compile(r"^['’]?s?,\s+(?:a|an|the|his|her|their|my|our|who|whose)\b|^\s+(?:was|is|had been)\s+(?:a|an|the|his|her|their|my|our|one)\b|"
                    r"\b(?:daughter|son|wife|husband|brother|sister|mother|father|uncle|aunt|cousin|friend|neighbour|neighbor|widow"
                    r"|years old|worked as)\b", re.I)
