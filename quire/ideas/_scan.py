"""The hidden text of a scanned PDF: a machine read it, so its letter sizes wobble, its hyphens are lost and its columns run together."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from statistics import median

from PIL import Image, ImageChops, ImageDraw, ImageFilter

WORD = re.compile(r"[^\W\d_]{2,}")
NOISE = re.compile("[^\\w\\s.,;:'\"()\\[\\]/&%$!?\u2013\u2014\u2018\u2019\u201c\u201d\u2022\u25cf\u25ba\u25c4\u00a9\u00ae\u00a7-]"
                   r"|[a-z][A-Z]{2}|\w[!?;:%$]\w|[^\w\s]{4}")
SMALL = set("a i an am as at be by do go he if in is it me my no of on or so to up us we".split())
OPENERS = SMALL | set("the this that these those then there they when what where which who why how you your and but for from his her she not one our was were with all each some most many".split())
CELL = 12  # points: how finely a page is searched for drawings
NARROW, WIDE = set("ijltfrI1.,;:!'|()[]-\u2019\u2018"), set("mwMW\u2014@%\u2026")


def _breadth(text: str) -> float:
    """About how wide a text is, in letters of its own size."""
    return sum(.29 if c in NARROW else .82 if c in WIDE else .25 if c == " " else .68 if c.isupper() else .47 for c in text)


def steady(pages: list) -> None:
    """Give the lines of ordinary text one size. Only what is large, or small, both by its letters and by its width counts as that."""
    segs = [s for p in pages for s in p.segs]
    long = [s for s in segs if len(s.text) >= 25] or segs
    if not long:
        return
    usual, wide = median(s.size for s in long), median((s.x1 - s.x0) / _breadth(s.text) for s in long)
    for s in segs:
        a, b = s.size / usual, (s.x1 - s.x0) / _breadth(s.text) / wide
        ratio = 1 if len(s.text) < 3 else min(a, b) if min(a, b) > 1.18 else max(a, b) if max(a, b) < .86 and len(s.text) > 25 else 1
        s.size = usual * round(ratio * 10) / 10
        if s.runs and re.search(r"[^\W\d_]\u00ac$", s.text):  # how some of them write a hyphen at the end of a line
            s.runs[-1][1] = s.runs[-1][1][:-1] + "-"
    _lone(pages, usual)


def _lone(pages: list, usual: float) -> None:
    """One small line in the middle of ordinary ones is a slip of the machine, not small print."""
    for p in pages:
        rows = sorted(p.segs, key=lambda s: s.y)
        for a, b, c in zip(rows, rows[1:], rows[2:]):
            if b.size < usual <= min(a.size, c.size):
                b.size = usual


def headers(pages: list) -> None:
    """Take out the running title and the page number above or below the text, though they are read a little differently each time."""
    usual = median(s.size for p in pages for s in p.segs)
    found = []  # (page, its segments, at the top, words, numbers)
    for p in pages:
        rows: list[list] = []
        for s in sorted(p.segs, key=lambda s: s.y):
            if rows and s.y - rows[-1][-1].y < .5 * s.size:
                rows[-1].append(s)
            else:
                rows.append([s])
        steps = sorted(b[0].y - a[-1].y for a, b in zip(rows, rows[1:]))
        for top in (True, False):
            order = rows if top else rows[::-1]
            if len(order) < 3 or abs(order[1][0].y - order[0][0].y) < 1.25 * steps[len(steps) // 2] or max(s.size for s in order[0]) > 1.18 * usual \
                    or top and max(s.size for s in order[1]) > 1.4 * usual:  # "Chapter 3" above the chapter's name
                continue
            text = " ".join(s.text for s in order[0])
            if len(text) < 90:
                found.append((p, order[0], top, "".join(re.findall(r"[^\W\d_]", text.casefold())), [int(n) for n in re.findall(r"\d{1,4}", text)]))
    alike = lambda a, b: a == b or min(len(a), len(b)) > 5 and SequenceMatcher(None, a, b).ratio() > .8  # noqa: E731
    shift = Counter((top, n - p.n) for p, _, top, _, numbers in found for n in numbers)
    seen: dict[tuple, list] = {}
    for p, row, top, words, numbers in found:
        seen.setdefault((top, words), []).append(p.n)
    names = list(seen)
    often = {(top, w): sum(len(seen[t, x]) for t, x in names if t == top and w and alike(w, x)) for top, w in names}
    for p, row, top, words, numbers in found:
        counted = any(shift[top, n - p.n] >= 3 for n in numbers)
        if counted or often[top, words] >= 3:
            p.segs = [s for s in p.segs if all(s is not r for r in row)]


def islands(segs: list, leading: float) -> list[list]:
    """Pieces of text that stand by themselves, the largest first. Lines hang together when one is right below the other."""
    out: list[list] = []
    for s in sorted(segs, key=lambda s: s.y):
        near = [i for i in out if any(s.y - o.y < 2.6 * max(leading, .9 * min(s.size, o.size)) and o.x0 < s.x1 and s.x0 < o.x1 for o in i[-12:])]
        row = [i for i in out if all(i is not n for n in near) and any(
            abs(s.y - o.y) < .35 * s.size and -2 < max(s.x0 - o.x1, o.x0 - s.x1) < s.size for o in i[-12:])]
        joined = [s]
        for i in near + row:
            joined = i + joined
            out = [o for o in out if o is not i]
        out.append(sorted(joined, key=lambda s: s.y))
    return sorted(out, key=lambda i: -sum(len(s.text) for s in i))


def arrange(page, leading: float, usual: float) -> tuple[list[list], list[list], bool]:
    """(the page's text, column by column, what stands beside it, whether scraps lie about as in a chart) in segments."""
    main: list[list] = []
    beside, scraps = [], []
    top = lambda i: i[0].y  # noqa: E731
    for i in islands(page.segs, leading):
        if main and all(len(s.text.split()) <= 3 and s.size < 1.15 * usual for s in i) and any(c.isalpha() for s in i for c in s.text):
            scraps.append(len(i))
        x0, x1, y0, y1 = min(s.x0 for s in i), max(s.x1 for s in i), i[0].y, i[-1].y
        by = [m for m in main if m[0].y - 2 <= y1 and y0 <= m[-1].y + 2 and (max(s.x1 for s in m) <= x0 or x1 <= min(s.x0 for s in m))]
        level = sum(any(abs(s.y - o.y) < .25 * s.size for m in by for o in m) for s in i)
        prose = by and median(len(s.text.split()) for s in by[0]) >= 6
        short = not any(c.isalpha() for s in i for c in s.text) or not prose and (median(len(s.text.split()) for s in i) <= 2 or len(i) < 2)
        if not by:
            main.append(i)
        elif level > .7 * len(i) and short:  # cells of a table, or the page numbers of a contents page
            main[main.index(by[0])] = sorted(by[0] + i, key=lambda s: s.y)
        elif len(by) == 1 and len(i) >= 8 and sum(len(s.text) for s in i) > .6 * sum(len(s.text) for s in by[0]):
            main.append(i)  # a second column
        else:
            beside.append(i)
    side = lambda i: [m for m in main if top(m) <= i[-1].y and top(i) <= m[-1].y]  # noqa: E731
    columns: list[list] = []
    for i in sorted(main, key=lambda i: (min(map(top, side(i))), min(s.x0 for s in i))):
        if columns and top(i) > columns[-1][-1].y:
            columns[-1] += i
        else:
            columns.append(list(i))
    return columns, sorted(beside, key=top), len(scraps) >= 3 and sum(scraps) >= 6


def drawing(page, picture: Image.Image, scale: float) -> bool:
    """Whether the scan shows a drawing or a photograph: a solid patch of ink where no words were read."""
    edges = ImageChops.subtract(picture.filter(ImageFilter.MaxFilter(3)), picture.filter(ImageFilter.MinFilter(3))).point(lambda v: 255 * (v > 60))
    draw, (w, h), rim = ImageDraw.Draw(edges), edges.size, int(.05 * edges.width)
    for s in page.segs:
        draw.rectangle([scale * s.x0 - 4, scale * (s.y - 1.1 * s.size) - 2, scale * s.x1 + 4, scale * (s.y + .4 * s.size) + 2], fill=0)
    for box in ((0, 0, rim, h), (w - rim, 0, w, h), (0, 0, w, rim), (0, h - rim, w, h)):
        draw.rectangle(box, fill=0)
    cell = max(1, round(CELL * scale))
    small = edges.resize((max(1, w // cell), max(1, h // cell)), Image.BOX)
    dots = small.load()
    left = {(x, y) for x in range(small.width) for y in range(small.height) if dots[x, y] > 14}
    while left:
        todo, patch = [left.pop()], []
        while todo:
            x, y = todo.pop()
            patch.append((x, y))
            near = {(x + i, y + j) for i in (-1, 0, 1) for j in (-1, 0, 1)} & left
            left -= near
            todo += near
        wide, tall = (max(c[k] for c in patch) - min(c[k] for c in patch) + 1 for k in (0, 1))
        if min(wide, tall) >= 8 and len(patch) > .38 * wide * tall or min(wide, tall) >= 5 and len(patch) > .8 * wide * tall:
            return True
    return False


def sense(pages: list) -> dict[int, float]:
    """For each page, how many of its words are used on another page too. Nonsense isn't."""
    words = {p.n: [w.casefold() for s in p.segs for w in WORD.findall(s.text)] for p in pages}
    if sum(map(len, words.values())) < 3000:
        return dict.fromkeys(words, 1.0)  # too short to know its words by
    on = Counter(w for found in words.values() for w in set(found))
    return {n: sum(on[w] > 1 for w in found) / max(1, len(found)) for n, found in words.items()}


def unstick(pages: list, real) -> int:
    """Part the words that were read as one ("ofthe") and mend those that were read as two ("man agers"), and correct two slips that scanners make. Only what isn't a word
    changes, and only into words that are, and that the book uses elsewhere. `real` says what is a word. Returns how many changed."""
    letters, changed = re.compile(r"[^\W\d_]+"), 0
    known = Counter(w.casefold() for p in pages for s in p.segs for w in letters.findall(s.text))
    if sum(known.values()) < 3000 or not {"the", "and", "of", "to"} <= {w for w, _ in known.most_common(12)}:
        return 0  # too short to know its words by, or not in English

    def fits(part: str, least: int) -> bool:
        return (part in SMALL and known[part] >= least or len(part) > 4 or len(part) > 2 and known[part] >= least) and real(part)

    def parted(word: str, edge: bool) -> str:
        low = word.casefold()
        if len(low) < 3 or word[1:] != low[1:] or real(word) or real(low):
            return word
        for seen, printed in ("d", "tl"), ("h", "li"):  # "litde" for little, "chmb" for climb
            for m in re.finditer(seen, word):
                right = word[:m.start()] + printed + word[m.end():]
                if len(right) > 4 and m.start() and real(right):
                    return right
        least = max(8 if edge else 3, 2 * known[low])  # a line's first and last word may be half of a broken one
        best = {0: (0, 0, ())}  # end of a part: (parts, minus the rarest one's count, where it was cut)
        for z in range(1, len(low) + 1):
            for a in range(max(0, z - 18), z):
                part = low[a:z]
                if a in best and (part != "i" or word[a:z] == "I") and (a or word[0] == low[0] or part in OPENERS or low[z:] in OPENERS) and fits(part, least):
                    n, rare, cuts = best[a]
                    best[z] = min(best.get(z, (9,)), (n + 1, max(rare, -known[part]) if n else -known[part], (*cuts, z)))
        n, _, cuts = best.get(len(low), (9, 0, ()))
        return " ".join(word[a:z] for a, z in zip((0, *cuts), cuts)) if n <= 6 else word

    def mended(m) -> str:
        whole = m[1] + m[2]
        return m[1] if known[whole.casefold()] and not (real(m[1]) and real(m[2])) and real(whole) else m[0]

    def capital(m) -> str:
        return f"{m[1]} {m[2]}" if (m[1] in SMALL or known[m[0].casefold()] < 3) and real(m[1]) and real(m[2]) else m[0]

    def spaced(m) -> str:
        return f"{m[1]}{m[2]} {m[3]}" if known[m[3].casefold()] > 1 and real(m[1]) and real(m[3]) else m[0]

    for p in pages:
        broken = False  # whether the line before ended within a word
        for seg in p.segs:
            last = len(seg.runs) - 1
            for k, run in enumerate(seg.runs):
                def part(m, k=k):
                    first, final = k == 0 and not m.start(), k == last and m.end() >= len(m.string.rstrip())
                    if first and broken or m.string[m.end():].rstrip() == "-":
                        return m[0]
                    return parted(m[0], first or final)
                text = re.sub("[\ufb00-\ufb06]", lambda m: unicodedata.normalize("NFKC", m[0]), run[1])  # "ff" as one letter
                text = re.sub(r"\b([A-Za-z][a-z]+)([A-Z][a-z]+)\b", capital, text)
                text = re.sub(r"\b([^\W\d_]{2,}) (?=([^\W\d_A-Z]{2,})\b)", mended, text)
                text = letters.sub(part, text)
                text = re.sub(r"(?<![\w.@/])([a-z]{2,})([.?!;:,])([A-Za-z][a-z]+)\b(?![.@/])", spaced, text)
                changed += text != run[1]
                run[1] = text
            tail = re.search(r"([^\W\d_]+)(-?)$", seg.text.rstrip())
            broken = bool(tail and (tail[2] or not real(tail[1])))
    return changed


def garbled(lines: list) -> bool:
    """Whether several lines of a page are signs instead of words, as when a crooked page was read."""
    bad = 0
    for li in lines:
        words = li.text.split()
        bad += sum(bool(NOISE.search(w)) for w in words) >= (1 if len(words) <= 3 else 2)
    return bad >= 4 and bad > .12 * len(lines)


def joined(known: Counter, x: str, y: str) -> bool:
    """Whether two pieces of text with a line's end between them are one word that lost its hyphen."""
    x, y = x.casefold(), y.casefold()
    whole, halves = known[x + y], (known[x], known[y])
    ordinary = [n >= 3 or n > .2 * whole for n in halves]
    return whole > 0 and not all(ordinary)
