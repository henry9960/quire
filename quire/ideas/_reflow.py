"""Turn a PDF into a book that reflows: its lines become paragraphs, and pages that can't be trusted become pictures."""
from __future__ import annotations

import ctypes
import io
import itertools
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from html import escape
from pathlib import Path
from statistics import median

from PIL import Image, ImageOps

from . import _scan
from ._spelling import Speller
from ..booktext import CJK
from ..build import CSS, EpubBuilder
from ..formats import _pdf_lock
from ..text import xml_text
from ..util import QuireError

ITALIC, BOLD, RAISED = 1, 2, 4
SCAN = "It's a scan."
SCREEN = (1264, 1680)  # the largest Kindle screen a page picture has to fill
STYLE = CSS + b"""p.gap { margin-top: 1em; text-indent: 0; }
div.sheet { text-align: center; page-break-before: always; page-break-after: always; }
div.sheet img { max-width: 100%; max-height: 100%; }
div.figure { text-align: center; margin: 1em 0; }
p.quote { margin: 1em 1.5em; text-indent: 0; }
p.note { font-size: .85em; text-indent: 0; margin: .5em 0; }
"""
ENDS = re.compile(r"[.!?:\u2026\u3002\uff01\uff1f][\"'\u201d\u2019\u00bb)\]\u300d\u300f]*$")
NOTE = re.compile(r"^(?:\(?\[?\d{1,3}[\]).]?|[*\u2020\u2021\u00a7\u00b6]{1,3})\s*\S")
NUMBER = re.compile(r"^[\W_]*(?:page|p\.|seite|p\u00e1gina)?\s*(?:\d{1,4}|[ivxlc]{1,7})(?:\s*(?:/|of|von|de)\s*\d{1,4})?[\W_]*$", re.I)
LISTED = re.compile(r"^(?:.{2,}?)[\s.\u00b7\u2026_]+(\d{1,4}|[ivxlc]{1,7})$", re.I)  # a line of a contents page
BULLET = re.compile(r"^(?:[\u2022\u25cf\u25aa\u2023\u2013\u2014*-]|\(?(?:\d{1,3}|[a-z]|[ivx]{1,5})[.)])$", re.I)
CHAPTER = re.compile(r"^(?:chapter|part|book|prologue|epilogue|preface|introduction|afterword|chapitre|partie|kapitel|teil|"
                     r"cap[i\u00ed]tulo|capitolo)\b[^.!?]{0,60}$", re.I)
BROKEN = re.compile(r"[^\W\d_]-$")  # a line that ends in the middle of a word
KEEP_HYPHEN = set("self ex half well all non twenty thirty forty fifty sixty seventy eighty ninety".split())


@dataclass
class Seg:
    """A stretch of characters on one line without a wide gap. y is the baseline, counted from the top of the page."""
    x0: float
    x1: float
    y: float
    size: float
    runs: list  # [[style, text], ...]
    cells: int = 1  # how many stretches a line was put together from
    gap: bool = False
    word: float = 0.0  # where its first word ends

    @property
    def text(self) -> str:
        return "".join(t for _, t in self.runs)


@dataclass
class Page:
    n: int
    width: float
    height: float
    segs: list[Seg] = field(default_factory=list)
    images: list[tuple] = field(default_factory=list)  # (x0, y0, x1, y1), from the top
    regions: list[list[Seg]] = field(default_factory=list)  # lines in reading order, one list for each column
    kind: str = "text"   # text, picture or blank
    reason: str = ""
    side: str = ""       # the few words that run up the side
    marks: list[tuple] = field(default_factory=list)  # where its lines and boxes are, but for level lines
    scan: bool = False   # a photograph of a page, with the words a machine read from it
    usable: bool = False  # and those words are good enough to be the book's text
    beside: list[list[Seg]] = field(default_factory=list)  # lines that stand next to a scan's text, in its margin


@dataclass
class Pdf:
    pages: list[Page]
    outline: list[tuple[int, str, int]]  # (depth, title, page)
    body: float = 10.0      # the size of ordinary text
    leading: float = 12.0   # from one line to the next
    measure: float = 0.0    # how wide a full column is
    indents: bool = True    # whether paragraphs begin with an indent
    known: Counter = field(default_factory=Counter)

    def scans(self, kinds: dict) -> bool:
        """Whether most of the text comes from scans."""
        return sum(p.scan and _kind(p, kinds) == "text" for p in self.pages) > .5 * sum(_kind(p, kinds) == "text" for p in self.pages)

    def summary(self) -> dict:
        kinds = Counter(p.kind for p in self.pages)
        scan = [p.n for p in self.pages if p.usable]
        return {"pages": len(self.pages), "text": kinds["text"], "blank": kinds["blank"],
                "scan": scan if len(scan) > .5 * (len(self.pages) - kinds["blank"]) else [],
                "pictures": [{"n": p.n, "reason": p.reason, "words": bool(p.segs)} for p in self.pages if p.kind == "picture"]}


# -- reading a page ------------------------------------------------------------------------------

def opened(path: Path):
    """The PDF, read into memory so that its file isn't held. Call with the lock held."""
    import pypdfium2 as pdfium
    try:
        doc = pdfium.PdfDocument(path.read_bytes())
    except pdfium.PdfiumError as e:
        raise QuireError("This PDF needs a password, so Quire can't read it." if "password" in str(e).lower()
                         else "This PDF is damaged and can't be opened.") from e
    doc.init_forms()  # or what was filled in on a form would be missing from the picture of its page
    if not len(doc):
        doc.close()
        raise QuireError("This PDF has no pages.")
    return doc


def _upright(page, raw):
    """A function from a point in the PDF's own space to one on the page as it is shown, from the top left."""
    w, h = page.get_size()
    x, y = ctypes.c_int(), ctypes.c_int()

    def at(px, py):
        raw.FPDF_PageToDevice(page, 0, 0, 100000, 100000, 0, px, py, x, y)
        return x.value * w / 100000, y.value * h / 100000
    (ox, oy), (ax, ay), (bx, by) = at(0, 0), at(1000, 0), at(0, 1000)
    a, b, c, d = (ax - ox) / 1000, (ay - oy) / 1000, (bx - ox) / 1000, (by - oy) / 1000
    return lambda px, py: (ox + a * px + c * py, oy + b * px + d * py)


def _style(raw, textpage, i, turn) -> tuple:
    """(size, style, from a mathematical font, can't be seen, doesn't run left to right) of the text object at a character."""
    flags, name, m = ctypes.c_int(), ctypes.create_string_buffer(200), raw.FS_MATRIX()
    raw.FPDFText_GetFontInfo(textpage, i, name, 200, flags)
    font = name.value.decode("utf-8", "replace")
    size = raw.FPDFText_GetFontSize(textpage, i)
    if raw.FPDFText_GetMatrix(textpage, i, m):
        size *= math.hypot(m.c, m.d) or 1
        (ox, oy), (ax, ay) = turn(0, 0), turn(m.a, m.b)
        sideways = abs(ay - oy) > .1 * math.hypot(ax - ox, ay - oy) or ax < ox
    else:
        sideways = False
    look = (ITALIC if flags.value & 64 or re.search("italic|oblique", font, re.I) else 0) | (
        BOLD if raw.FPDFText_GetFontWeight(textpage, i) >= 600 or re.search(r"bold|black|heavy|demi", font, re.I) else 0)
    obj = raw.FPDFText_GetTextObject(textpage, i)
    hidden = bool(obj) and raw.FPDFTextObj_GetTextRenderMode(obj) == raw.FPDF_TEXTRENDERMODE_INVISIBLE
    return size, look, bool(re.search(r"CMMI|CMSY|CMEX|MSBM|MSAM|MTMI|MTSY|Math", font)), hidden, sideways


def _is_math(ch: str) -> bool:
    return "\u2200" <= ch <= "\u22ff" or "\u2a00" <= ch <= "\u2aff" or "\U0001d400" <= ch <= "\U0001d7ff" or ch in "\u2320\u2321\u27e8\u27e9"


def _characters(raw, textpage, turn):
    """[(character, x0, x1, baseline, size, style, space before)], the same for those that run up the side, and what was odd about them."""
    upright, side, styles, odd, space, high, hole = [], [], {}, Counter(), False, 0, None
    box, ox, oy = raw.FS_RECTF(), ctypes.c_double(), ctypes.c_double()
    for i in range(textpage.count_chars()):
        code = raw.FPDFText_GetUnicode(textpage, i)
        if 0xd800 <= code < 0xdc00:  # half of a character from outside the first 65,536
            high = code
            continue
        if 0xdc00 <= code < 0xe000:
            code, high = (0x10000 + ((high - 0xd800) << 10) + code - 0xdc00) if high else 0xfffd, 0
        ch = "-" if code in (0xfffe, 2) else chr(code) if code < 0x110000 else "\ufffd"  # PDFium's marks for a hyphen at the end of a line
        if ch.isspace():
            space, hole = True, None
            continue
        obj = raw.FPDFText_GetTextObject(textpage, i)
        key = ctypes.addressof(obj.contents) if obj else 0
        if key not in styles:
            styles[key] = _style(raw, textpage, i, turn)
        size, look, maths, hidden, sideways = styles[key]
        out = side if sideways else upright
        if ch == "\ufffd" or unicodedata.category(ch) in ("Cc", "Co", "Cn"):
            odd["unreadable"] += 1
            if not space and out and out[-1][0].isalpha():  # a bullet is no loss, a letter in a word is
                odd["holes"] += 1
            elif raw.FPDFText_GetLooseCharBox(textpage, i, box):
                hole = turn(box.right, box.top)[0]
            continue
        if ch == "\u00ad":
            ch = "-"
        if not raw.FPDFText_GetLooseCharBox(textpage, i, box) or not raw.FPDFText_GetCharOrigin(textpage, i, ox, oy):
            continue
        (ax, _), (bx, _), (_, y) = turn(box.left, box.bottom), turn(box.right, box.top), turn(ox.value, oy.value)
        x0, x1 = min(ax, bx), max(ax, bx)
        odd["holes"] += hole is not None and ch.isalpha() and abs(x0 - hole) < .25 * size  # it was the word's first letter
        hole = None
        odd["hidden"] += hidden
        odd["sideways"] += sideways
        odd["maths"] += maths or _is_math(ch)
        odd["backwards"] += unicodedata.bidirectional(ch) in ("R", "AL")
        if out and out[-1][0] == ch and abs(out[-1][1] - x0) < .1 * size and abs(out[-1][3] - y) < .1 * size:
            continue  # drawn twice to look bold
        for c in unicodedata.normalize("NFKC", ch) if "\ufb00" <= ch <= "\ufb06" else ch:
            out.append((c, x0, x1, y, size, look, space))
            space = False
    if len(side) > .3 * len(upright):  # then they aren't a mere note in the margin
        return upright + side, [], odd
    return upright, side, odd


def _segments(chars) -> list[Seg]:
    out: list[Seg] = []
    cur, last = None, ""
    for ch, x0, x1, y, size, look, space in chars:
        big = max(size, cur.size) if cur else size
        if cur is None or abs(y - cur.y) > .6 * big or not -.8 * big < x0 - cur.x1 < big:
            cur, last = Seg(x0, x1, y, size, []), ""
            out.append(cur)
        elif size > 1.2 * cur.size and cur.y < y - .12 * size:  # what came before was a raised number
            cur.runs, cur.y, cur.size = [[s | RAISED, t] for s, t in cur.runs], y, size
        elif size > 1.2 * cur.size:
            cur.y, cur.size = y, size
        if size < .85 * cur.size and y < cur.y - .12 * cur.size:
            look |= RAISED
        gap = x0 - cur.x1
        apart = bool(last) and (space and not (CJK.match(ch) and CJK.match(last)) or gap > .5 * big)
        if apart:
            cur.runs[-1][1] += " "
        if not last or not cur.gap and not apart and not CJK.match(ch):
            cur.word = x1
        else:
            cur.gap = True
        if cur.runs and cur.runs[-1][0] == look:
            cur.runs[-1][1] += ch
        else:
            cur.runs.append([look, ch])
        cur.x0, cur.x1, last = min(cur.x0, x0), max(cur.x1, x1), ch
    seen, kept = set(), []
    for s in out:
        s.gap = False  # it only told that the first word was over
        key = (s.text, round(s.x0), round(s.y))
        if key not in seen:
            seen.add(key)
            kept.append(s)
    return _drop_caps(kept)


def _drop_caps(segs: list[Seg]) -> list[Seg]:
    """Put a chapter's large first letter back in front of its word."""
    usual = Counter(round(s.size, 1) for s in segs for _ in s.text).most_common(1)
    for cap in [s for s in segs if len(s.text) <= 2 and s.text[:1].isalpha() and s.size > 1.9 * usual[0][0]] if usual else ():
        beside = [s for s in segs if s is not cap and s.size < .7 * cap.size and cap.x1 - 3 <= s.x0 <= cap.x1 + 1.5 * s.size
                  and cap.y - cap.size < s.y <= cap.y + .3 * s.size]
        if beside:
            first = min(beside, key=lambda s: s.y)
            first.runs.insert(0, [first.runs[0][0], cap.text])
            for s in beside:
                s.x0 = cap.x0
            segs = [s for s in segs if s is not cap]
    return segs


def _drawn(raw, page, turn) -> tuple[list, Counter, list]:
    """Where the page's pictures are, how many lines, boxes and other shapes it has, and where those are that aren't level lines."""
    images, shapes, marks, w, h = [], Counter(), [], *page.get_size()
    kinds = [raw.FPDF_PAGEOBJ_PATH, raw.FPDF_PAGEOBJ_IMAGE, raw.FPDF_PAGEOBJ_SHADING]
    fill, stroke = ctypes.c_int(), ctypes.c_int()
    for obj in itertools.islice(page.get_objects(filter=kinds), 4000):
        try:
            box, inside = obj.get_bounds(), getattr(obj, "container", None)
            while inside is not None:
                box, inside = inside.get_matrix().on_rect(*box), getattr(inside, "container", None)
        except Exception:  # noqa: BLE001 - a shape PDFium can't place isn't drawn either
            continue
        (ax, ay), (bx, by) = turn(box[0], box[1]), turn(box[2], box[3])
        x0, x1, y0, y1 = max(0, min(ax, bx)), min(w, max(ax, bx)), max(0, min(ay, by)), min(h, max(ay, by))
        wide, tall = x1 - x0, y1 - y0
        if wide < 0 or tall < 0:
            continue
        if obj.type == raw.FPDF_PAGEOBJ_IMAGE:
            if wide > 1 and tall > 1:
                images.append((x0, y0, x1, y1))
            continue
        if obj.type == raw.FPDF_PAGEOBJ_PATH and raw.FPDFPath_GetDrawMode(obj, fill, stroke) and not fill.value and not stroke.value:
            continue
        if wide * tall > .8 * w * h:
            continue  # the paper's colour
        shapes["across" if tall <= 2.5 and wide >= 20 else "down" if wide <= 2.5 and tall >= 8 else "box" if wide > 15 and tall > 8 else "other"] += 1
        if max(wide, tall) >= 8 and not (tall <= 2.5 and wide >= 20):
            marks.append((x0, y0, x1, y1))
    return _merged(images), shapes, marks


def _written_on(raw, page) -> bool:
    """Whether something was filled in, typed or drawn on top of the page. That isn't part of its text."""
    kinds = {raw.FPDF_ANNOT_WIDGET, raw.FPDF_ANNOT_FREETEXT, raw.FPDF_ANNOT_INK, raw.FPDF_ANNOT_STAMP}
    for i in range(min(500, raw.FPDFPage_GetAnnotCount(page))):
        if annot := raw.FPDFPage_GetAnnot(page, i):
            try:
                if raw.FPDFAnnot_GetSubtype(annot) in kinds and raw.FPDFAnnot_GetAP(annot, raw.FPDF_ANNOT_APPEARANCEMODE_NORMAL, None, 0) > 2:
                    return True
            finally:
                raw.FPDFPage_CloseAnnot(annot)
    return False


def _merged(boxes: list[tuple]) -> list[tuple]:
    """Pictures are often stored in strips. Those that touch become one."""
    out: list[tuple] = []
    for box in sorted(boxes[:600], key=lambda b: (b[1], b[0])):
        again = True
        while again:
            again = False
            for other in out:
                if box[0] <= other[2] + 2 and other[0] <= box[2] + 2 and box[1] <= other[3] + 2 and other[1] <= box[3] + 2:
                    out.remove(other)
                    box, again = (min(box[0], other[0]), min(box[1], other[1]), max(box[2], other[2]), max(box[3], other[3])), True
                    break
        out.append(box)
    return out


def _read(raw, doc, n: int) -> Page:
    page = doc[n]
    try:
        textpage = page.get_textpage()
        try:
            turn = _upright(page, raw)
            chars, side, odd = _characters(raw, textpage, turn)
            images, shapes, marks = _drawn(raw, page, turn)
        finally:
            textpage.close()
        out, extra = Page(n + 1, *page.get_size(), _segments(chars), images), _written_on(raw, page)
        out.side, out.marks = "".join(" " * c[6] + c[0] for c in side).strip(), marks
    finally:
        page.close()
    columns, reason = _columns(out.segs)
    out.regions = [_lines(c) for c in columns]
    area = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in images) / max(1, out.width * out.height)
    if not chars and not side and not images and not sum(shapes.values()) and not odd and not extra:
        out.kind = "blank"
        return out
    out.reason = extra and "It was filled in or written on." or _doubt(chars, odd, area, shapes) or reason or \
        next(filter(None, map(_table, out.regions)), "")
    out.kind = "picture" if out.reason else "text"
    out.scan = bool(chars) and out.reason == SCAN
    return out


def _doubt(chars, odd, area, shapes) -> str:
    """Why a page is better kept as a picture, or nothing."""
    n = len(chars)
    if area > .5 and (not n or odd["hidden"] > n / 2):
        return SCAN
    if not n:
        return "Its letters can't be read as text." if odd["unreadable"] else "It's a picture." if area else "It's a drawing."
    if area > .4:
        return "It's mostly a picture."
    letters = [c[0].casefold() for c in chars if c[0].isascii() and c[0].isalpha()]
    if odd["unreadable"] > .05 * n or odd["holes"] > 2 or len(letters) > max(200, .8 * n) and \
            not .15 < sum(c in "aeiouy" for c in letters) / len(letters) < .7:
        return "Its letters can't be read as text."
    if odd["sideways"] > .3 * n:
        return "Its text runs sideways."
    if odd["backwards"] > .2 * n:
        return "Its text runs from right to left."
    if n > 20 and sum(bool(CJK.match(c[0])) for c in chars) > .5 * n:
        down = sum(abs(b[1] - a[1]) < .3 * a[4] and .5 * a[4] < b[3] - a[3] < 2 * a[4] for a, b in zip(chars, chars[1:]))
        if down > .5 * n:
            return "Its text runs from top to bottom."
    if odd["maths"] >= 12 or odd["maths"] > .02 * n and odd["maths"] > 4:
        return "It has formulas."
    if shapes["down"] >= 2 and shapes["across"] >= 3 or shapes["box"] >= 6:
        return "It has a table or a chart."
    if shapes["other"] >= 25:
        return "It has a drawing or a chart."
    return ""


# -- from pieces to lines and columns ----------------------------------------------------------------

def _columns(segs: list[Seg]) -> tuple[list[list[Seg]], str]:
    """The page's text in reading order, one list for each column or full-width part."""
    segs = sorted(segs, key=lambda s: (s.y, s.x0))
    if len(segs) < 12:
        return [segs] if segs else [], ""
    left, right = min(s.x0 for s in segs), max(s.x1 for s in segs)
    width, best = right - left, None
    for at, _ in Counter(round(s.x0) for s in segs if left + .3 * width < s.x0 < left + .72 * width).most_common(12):
        gutter = at - 1.5
        beyond, before = [s for s in segs if s.x0 >= gutter], [s for s in segs if s.x1 <= gutter + 1]
        paired = [s.y for s in beyond if any(abs(s.y - o.y) < .7 * s.size for o in before)]
        # Lines over the full width above and below the columns, such as a summary, say nothing against them.
        across = sum(s.x0 < gutter and s.x1 > gutter + 1 and min(paired) < s.y < max(paired) for s in segs) if paired else 0
        if min(len(beyond), len(before)) < 5 or across > .5 * min(len(beyond), len(before)):
            continue
        # Real columns are mostly full lines, side by side. A table's or a contents page's aren't.
        full = [median(s.x1 - s.x0 for s in side) / max(1, max(s.x1 for s in side) - min(s.x0 for s in side)) for side in (before, beyond)]
        beside = len(paired)
        apart = min(s.x0 for s in beyond) - max(s.x1 for s in before)
        if min(full) > .6 and beside >= 4 and apart > 4 and median(len(s.text) for s in beyond) > 14:
            score = min(len(beyond), len(before)) - 2 * across
            if best is None or score > best[0]:
                best = (score, gutter)
    if best is None:
        rows = Counter(line.cells for line in _lines(segs) if line.gap)
        if sum(c for n, c in rows.items() if n >= 3) >= 8 and median(len(s.text) for s in segs) > 14:
            return [segs], "Its text has more than two columns."
        return [segs], ""
    out, sides, gutter = [], ([], []), best[1]
    full: list[Seg] = []

    def flush():
        out.extend(filter(None, map(list, sides)))
        for side in sides:
            side.clear()
    for s in segs:
        if s.x0 < gutter and s.x1 > gutter + 1:
            flush()
            full.append(s)
            continue
        if full:
            out.append(full)
            full = []
        sides[s.x0 >= gutter].append(s)
    flush()
    if full:
        out.append(full)
    return out, ""


def _lines(segs: list[Seg]) -> list[Seg]:
    rows: list[list[Seg]] = []
    for s in sorted(segs, key=lambda s: (s.y, s.x0)):
        if rows and abs(s.y - rows[-1][0].y) < .35 * min(s.size, rows[-1][0].size):
            rows[-1].append(s)
        else:
            rows.append([s])
    out = []
    for row in rows:
        row.sort(key=lambda s: s.x0)
        main = max(row, key=lambda s: len(s.text) * s.size)
        line = Seg(row[0].x0, row[0].x1, main.y, main.size, [list(r) for r in row[0].runs], word=row[0].word)
        for a, b in zip(row, row[1:]):
            wide = b.x0 - a.x1 > 1.6 * main.size
            line.gap |= wide and not BULLET.match(a.text)
            line.cells += wide and not BULLET.match(a.text)
            line.runs[-1][1] += " "
            line.runs += [list(r) for r in b.runs]
            line.x1 = max(line.x1, b.x1)
        out.append(line)
    return out


def _table(lines: list[Seg]) -> str:
    """Three or more rows in a run that fall into cells make a table, unless they are lines of a contents page."""
    run, misses = [], 0
    for line in [*lines, None, None]:
        if line is not None and line.gap:
            run.append(line)
            misses = 0
            continue
        misses += 1
        if misses < 2:
            continue
        if len(run) >= 3 and not (all(r.cells == 2 for r in run) and sum(bool(LISTED.match(r.text)) for r in run) > .7 * len(run)):
            return "It has a table."
        run = []
    return ""


# -- the document as a whole --------------------------------------------------------------------------

def analyse(path: Path, job=None) -> Pdf:
    import pypdfium2.raw as raw
    with _pdf_lock:
        doc = opened(path)
    try:
        total, pages = len(doc), []
        if job:
            job.total = total
        for n in range(total):
            if job:
                job.step(f"Reading page {n + 1:,} of {total:,}")
                job.done = n
            with _pdf_lock:  # let go after each page, since covers and other books need PDFium too
                try:
                    pages.append(_read(raw, doc, n))
                except (OSError, ValueError, RuntimeError):  # PdfiumError is a RuntimeError
                    pages.append(Page(n + 1, 600, 800, kind="picture", reason="It couldn't be read as text."))
        with _pdf_lock:
            outline = _outline(doc, total)
        _scans(pages, doc, job)
    finally:
        with _pdf_lock:
            doc.close()
    pdf = Pdf(pages, outline)
    _measure(pdf)
    _running(pdf)
    _drawings(pdf)
    for page in pages:
        for line in (li for region in page.regions for li in region):
            pdf.known.update(re.findall(r"[^\W\d_]+(?:-[^\W\d_]+)*", " ".join(line.text.casefold().split()[1:-1])))
    return pdf


def _scans(every: list[Page], doc, job=None) -> None:
    """Put the words of scanned pages in order, and find the pages where they are good enough to use."""
    pages = [p for p in every if p.scan]
    if not pages:
        return
    _scan.steady(pages)
    _scan.headers(pages)
    with Speller() as real:
        if real:
            _scan.unstick(pages, real)
    sense, steps = _scan.sense(every), Counter()
    for p in pages:
        ys = sorted(s.y for s in p.segs)
        steps.update(round(b - a, 1) for a, b in zip(ys, ys[1:]) if 7 < b - a < 40)
    leading = max(steps, key=lambda s: sum(steps[round(s + d / 10, 1)] for d in range(-3, 4))) if steps else 14
    usual = median(s.size for p in pages for s in p.segs) if any(p.segs for p in pages) else 10
    if job:
        job.total = len(pages)
    for i, p in enumerate(pages):
        if job:
            job.step(f"Looking at scan {i + 1:,} of {len(pages):,}")
            job.done = i
        p.images = []  # the photograph of the whole page
        main, beside, scraps = _scan.arrange(p, leading, usual)
        p.regions, p.beside = [_lines(c) for c in main], [_lines(c) for c in beside]
        words = sum(len(s.text.split()) for s in p.segs)
        if p.n == 1 or words < 20:
            p.reason = "It's a scan with few words." if p.n > 1 else SCAN
        elif any(map(_table, p.regions)):
            p.reason = "It's a scan with a table."
        elif sense[p.n] < .5 or _scan.garbled([li for r in p.regions for li in r]):
            p.reason = "It's a scan, and its words make no sense."
        elif scraps or _drawn_on(doc, p):
            p.reason = "It's a scan with a picture or a chart."
        else:
            p.usable = True


def _drawn_on(doc, page: Page) -> bool:
    with _pdf_lock:
        sheet = doc[page.n - 1]
        try:
            image = sheet.render(scale=.75, grayscale=True).to_pil().convert("L")
        finally:
            sheet.close()
    return _scan.drawing(page, image, .75)


def _drawings(pdf: Pdf) -> None:
    """Keep a page with a small drawing as a picture. A publisher's mark that is on many pages doesn't count."""
    key = lambda box: tuple(round(v / 4) for v in box)  # noqa: E731
    often = Counter(k for p in pdf.pages for k in {key(m) for m in p.marks})
    for p in pdf.pages:
        if p.kind == "text" and sum(often[key(m)] < 3 for m in p.marks) >= 5:
            p.kind, p.reason = "picture", "It has a drawing or a chart."


def _outline(doc, total: int) -> list[tuple[int, str, int]]:
    out = []
    try:
        for mark in itertools.islice(doc.get_toc(), 3000):
            dest = mark.get_dest()
            at, title = dest.get_index() if dest else None, " ".join(xml_text(mark.get_title() or "").split())
            if title and at is not None and 0 <= at < total:
                out.append((mark.level, title[:200], at + 1))
    except Exception:  # noqa: BLE001 - a damaged outline only costs the ready-made contents
        return []
    named = [t for _, t, _ in out if not re.fullmatch(r"[\W\d_]{8,}|\S*[a-z_-]\d{3,}(?:\.\w{3,4})?", t, re.I)]
    return out if len(out) > 1 and len(named) > .5 * len(out) else []  # a scanner's own names for its files say nothing


def _measure(pdf: Pdf) -> None:
    pages = [p for p in pdf.pages if p.kind == "text" or p.usable] or pdf.pages
    lines = [(li, region) for p in pages for region in p.regions for li in region]
    sizes = Counter()
    for li, _ in lines:
        sizes[round(li.size * 2) / 2] += len(li.text)
    if not sizes:
        return
    pdf.body = sizes.most_common(1)[0][0]
    steps, widths = Counter(), []
    for p in pages:
        for region in p.regions:
            plain = [li for li in region if abs(li.size - pdf.body) < .06 * pdf.body]
            steps.update(round(b.y - a.y, 1) for a, b in zip(plain, plain[1:]) if .8 * pdf.body < b.y - a.y < 3 * pdf.body)
            if len(plain) >= 8 and len(p.regions) < 3:
                widths.append(_edge(plain) - _margin(plain))
    if steps:  # the commonest step, with its near neighbours
        pdf.leading = max(steps, key=lambda s: sum(steps[round(s + d / 10, 1)] for d in range(-3, 4)))
    else:
        pdf.leading = 1.2 * pdf.body
    pdf.measure = median(widths) if widths else 0
    indented = apart = 0
    for p in pages:
        for region in p.regions:
            left = _margin(region)
            for a, b in zip(region, region[1:]):
                apart += b.y - a.y > 1.25 * pdf.leading and abs(b.size - a.size) < .1
                indented += .6 * pdf.body < b.x0 - left < 5 * pdf.body and abs(a.x0 - left) < 2 and b.y - a.y < 1.25 * pdf.leading
    pdf.indents = indented >= (.3 if sum(p.usable for p in pages) > .5 * len(pages) else 1) * apart


def _margin(lines: list[Seg]) -> float:
    """Where a column's lines begin, leaving out one that sticks out."""
    starts = Counter(round(li.x0) for li in lines)
    enough = max(2, .08 * len(lines))
    return min((x for x, n in starts.items() if sum(starts[x + d] for d in (-1, 0, 1)) >= enough), default=min((li.x0 for li in lines), default=0))


def _edge(lines: list[Seg]) -> float:
    ends = sorted(li.x1 for li in lines)
    return ends[-1 - len(ends) // 25] if ends else 0


def _running(pdf: Pdf) -> None:
    """Take out page numbers, and the title or chapter name repeated at the top or bottom of every page."""
    key = lambda li: re.sub(r"[\d\W_]+", " ", li.text.casefold()).strip()  # noqa: E731
    ends = []  # (page, region, line, at the top, how far from the next line)
    for p in pdf.pages:
        if p.scan:
            continue  # _scan.headers has done those
        lines = sorted(((li, region) for region in p.regions for li in region), key=lambda x: x[0].y)
        rows = sorted({round(li.y, 1) for li, _ in lines})
        for top in (True, False):
            order = rows if top else rows[::-1]
            for depth, y in enumerate(order[:2]):
                after = next((abs(o - y) for o in order[depth + 1:] if abs(o - y) > 2), 999)
                ends += [(p, region, li, top, depth, after) for li, region in lines if abs(li.y - y) < .06]
    same = Counter()
    for p, _, li, top, *_ in ends:
        for at in {round(li.y / 6), round(li.y / 6 + .5)}:
            same[key(li), top, at] += 1
    places = Counter((top, round(li.y / 3)) for _, _, li, top, depth, after in ends if depth == 0 and after > 1.4 * pdf.leading)
    repeated = Counter((top, round(li.y / 3)) for _, _, li, top, depth, after in ends if depth == 0 and after > 1.4 * pdf.leading and max(
        same[key(li), top, round(li.y / 6)], same[key(li), top, round(li.y / 6 + .5)]) > 1)
    count, gone, whole = sum(bool(p.segs) for p in pdf.pages), set(), Counter(li.text for _, _, li, *_ in ends)
    for p, region, li, top, depth, after in sorted(ends, key=lambda e: e[4]):
        big, words = li.size > 1.15 * pdf.body, key(li)
        if depth and (p.n, top) not in gone or CHAPTER.match(li.text) and whole[li.text] == 1:
            continue
        often = max(same[words, top, round(li.y / 6)], same[words, top, round(li.y / 6 + .5)])
        there, again = (sum(c[top, round(li.y / 3) + d] for d in (-1, 0, 1)) for c in (places, repeated))
        steady = there >= max(4, .4 * count) and again >= .5 * there  # where every page has a line of its own there, they are titles
        if NUMBER.match(li.text) and not big and (after > 1.15 * pdf.leading or often >= 3) \
                or words and often >= max(3, .4 * count if big else 3) and len(li.text) < 120 and (after > 1.15 * pdf.leading or often > .4 * count) \
                or steady and not big and after > 1.4 * pdf.leading and len(li.text) < 80 and not depth:
            region[:] = [x for x in region if x is not li]
            gone.add((p.n, top))
    sides = Counter(p.side for p in pdf.pages)
    for p in pdf.pages:
        p.side = p.side if sides[p.side] < 3 else ""
    logos = Counter(tuple(round(v / 4) for v in box) for p in pdf.pages for box in p.images)
    for p in pdf.pages:
        p.images = [b for b in p.images if logos[tuple(round(v / 4) for v in b)] < 3 or (b[2] - b[0]) * (b[3] - b[1]) > .1 * p.width * p.height]
        p.regions = [r for r in p.regions if r]


# -- from lines to paragraphs --------------------------------------------------------------------------

@dataclass
class Block:
    kind: str                       # p, h, verse, center, note, figure, picture
    page: int
    lines: list[Seg] = field(default_factory=list)
    box: tuple = ()
    gap: bool = False               # stands apart from what is above it
    flush: bool = True              # its first line isn't indented
    full: bool = False              # its last line reaches the edge, so it may go on elsewhere
    room: float = 0.0               # what is left on its last line
    offset: float = 0.0             # how far it stands in from the margin
    size: float = 0.0
    joined: list = field(default_factory=list)   # (line number, page) where another page begins
    level: int = 0
    id: str = ""
    title: str = ""                 # the heading on a page kept as a picture, for the contents

    @property
    def text(self) -> str:
        return " ".join(li.text for li in self.lines)

    @property
    def aside(self) -> bool:
        """Set in from the margin as a whole, like a quotation."""
        return self.kind == "p" and len(self.lines) > 1 and self.offset > self.size and abs(self.lines[1].x0 - self.lines[0].x0) < 2


def _first_word(li: Seg) -> float:
    return li.word - li.x0


def page_blocks(pdf: Pdf, page: Page) -> list[Block]:
    out, notes = [], []
    for region in page.regions:
        body, small = _notes(pdf, region)
        notes += small
        out += _paragraphs(pdf, page, body)
    for box in page.images:
        if box[3] - box[1] < 8 or box[2] - box[0] < 20:
            continue  # a bullet or a rule
        mid = (box[0] + box[2]) / 2
        inline = box[3] - box[1] < 36  # a formula in the middle of a paragraph comes after it
        above = [i for i, b in enumerate(out) if b.lines and (b.lines[0].y <= box[3] if inline else b.lines[-1].y <= box[1] + pdf.body)
                 and b.lines[0].x0 - 40 <= mid <= max(li.x1 for li in b.lines) + 40]
        out.insert(above[-1] + 1 if above else 0, Block("figure", page.n, box=box))
    if page.side:
        notes.append([Seg(0, page.width, 0, .8 * pdf.body, [[0, page.side]])])
    for region in page.beside:
        for i, li in enumerate(region):
            if not i or li.y - region[i - 1].y > 1.6 * pdf.leading:
                out.append(Block("side", page.n, size=li.size))
            out[-1].lines.append(li)
    return out + [Block("note", page.n, note, size=note[0].size) for note in notes]


def _notes(pdf: Pdf, region: list[Seg]) -> tuple[list[Seg], list[list[Seg]]]:
    """Split the footnotes off the end of a column."""
    at = len(region)
    while at and region[at - 1].size <= .93 * pdf.body:
        at -= 1
    while at < len(region) and not NOTE.match(region[at].text):
        at += 1
    if at == len(region) or at == 0:
        return region, []
    notes: list[list[Seg]] = []
    for li in region[at:]:
        if notes and not (NOTE.match(li.text) and (li.x0 >= notes[-1][0].x0 - 2 and (li.runs[0][0] & RAISED or not li.text[0].isdigit()
                                                                                     or _next(notes[-1][0], li)))):
            notes[-1].append(li)
        else:
            notes.append([li])
    return region[:at], notes


def _next(a: Seg, b: Seg) -> bool:
    x, y = (re.search(r"\d+", s.text) for s in (a, b))
    return bool(x and y) and int(y[0]) == int(x[0]) + 1


def _paragraphs(pdf: Pdf, page: Page, lines: list[Seg]) -> list[Block]:
    if not lines:
        return []
    left, right = _margin(lines), _edge(lines)
    if len(page.regions) == 1 and pdf.measure:
        right = max(right, min(left, lines[0].x0) + pdf.measure - 1)
    middle, scan = (left + right) / 2, page.scan
    centred = [(not scan or li.x1 - li.x0 < .6 * (right - left)) and abs((li.x0 + li.x1) / 2 - middle) < .03 * (right - left)
               and li.x0 > left + 1.5 * li.size and li.x1 < right - 1.5 * li.size
               for li in lines]
    if scan:  # a line in the middle of a paragraph is easily just as wide on both sides
        far = [True, *(b.y - a.y > 1.25 * pdf.leading for a, b in zip(lines, lines[1:])), True]
        centred = [c and (far[i] and far[i + 1] or li.x1 - li.x0 < .45 * (right - left)) for i, (c, li) in enumerate(zip(centred, lines))]
    edge = [right] * len(lines)
    if scan:  # a narrow column with a wide box under it has two edges
        for i, j in itertools.pairwise([i for i, f in enumerate(far) if f]):
            most = max(li.x1 for li in lines[i:j])
            if j - i >= 4 and most - min(li.x0 for li in lines[i:j]) > .5 * (right - left):
                edge[i:j] = [most] * (j - i)
    i = 0
    while i < len(lines):  # a quotation set in from both sides has an edge of its own
        j = i
        while j + 1 < len(lines) and abs(lines[j + 1].x0 - lines[i].x0) < 2:
            j += 1
        if j > i:
            centred[i:j + 1] = [False] * (j - i + 1)
        most = max(li.x1 for li in lines[i:j + 1])
        if j - i >= 2 and lines[i].x0 > left + .7 * pdf.body and sum(li.x1 > most - 4 * li.size for li in lines[i:j]) > .6 * (j - i):
            edge[i:j + 1] = [most] * (j - i + 1)
        i = j + 1

    def room(i, li):
        """What would be left on line i if the first word of `li` had been put there."""
        return edge[i] - lines[i].x1 - .28 * lines[i].size - _first_word(li)

    out: list[Block] = []
    for i, li in enumerate(lines):
        big = li.size > 1.12 * pdf.body
        cur, prev = out[-1] if out else None, lines[i - 1] if i else None
        step = li.y - prev.y if prev else 0
        apart = bool(prev) and step > 1.25 * max(pdf.leading, 1.15 * max(li.size, prev.size) if big else 0)
        if cur is None:
            new = True
        elif big or cur.kind == "h":
            alike = abs(li.size - cur.size) < (.06 if not scan else .35 if min(li.size, cur.size) > 1.8 * pdf.body else .2) * li.size
            new = not (big and cur.kind == "h" and alike and (step < 2.4 * li.size if scan else not apart and len(cur.lines) < 4))
        else:
            shift = li.x0 - prev.x0
            hanging = len(cur.lines) == 1 and shift > 0 and room(i - 1, li) < 0 and bool(NOTE.match(prev.text)
                                                                                         or BULLET.match(prev.text.split(" ")[0]))
            title = scan and len(cur.lines) == 1 and cur.gap and room(i - 1, li) > 1.5 * pdf.body and not li.text[:1].islower()
            new = (apart or step <= 0 or title or scan and bool(BULLET.match(li.text.split(" ")[0]))
                   or not (scan and _unfinished(prev, li)) and (
                   abs(li.size - prev.size) > .08 * pdf.body or centred[i] or centred[i - 1]
                   or shift > .7 * pdf.body and not hanging
                   or shift < -.7 * pdf.body and not (len(cur.lines) == 1 and (prev.x0 - left < 6 * pdf.body or scan and shift > -3 * pdf.body))
                   or room(i - 1, li) > (.2 if not scan else 1.5 if ENDS.search(prev.text) else 8) * pdf.body and not BROKEN.search(prev.text)))
        if new:
            kind = "h" if big else "center" if centred[i] else "p"
            cur = Block(kind, page.n, gap=apart, flush=li.x0 <= left + .6 * pdf.body, offset=li.x0 - left, size=li.size)
            out.append(cur)
        cur.lines.append(li)
        cur.room = edge[i] - li.x1
        cur.full = cur.room < 6 * li.size
    return _shape(pdf, out, scan)


def _unfinished(a: Seg, b: Seg) -> bool:
    """Whether a sentence plainly runs on from one line to the next. In a scan that says more than where the lines begin and end."""
    return not ENDS.search(a.text) and b.text.lstrip("\"'(\u201c\u2018")[:1].islower()


def _shape(pdf: Pdf, blocks: list[Block], scan: bool = False) -> list[Block]:
    """Find the headings that aren't in large type, and the lines of a poem."""
    for i, b in enumerate(blocks):
        text = b.text
        bold = all(s & BOLD for li in b.lines for s, t in li.runs if t.strip())
        alone = (b.gap or not i) and (i + 1 == len(blocks) or blocks[i + 1].gap or blocks[i + 1].kind == "h")
        if b.kind in ("p", "center") and len(b.lines) <= 2 and any(c.isalpha() for c in text):
            if bold and len(text) < 100 and (b.gap or not i or alone) and text[-1] not in ".,;" or alone and CHAPTER.match(text):
                b.kind = "h"
        after = blocks[i + 1] if i + 1 < len(blocks) else None
        if scan and b.kind == "p" and len(b.lines) == 1 and b.gap and b.room > 5 * pdf.body and text[-1].isalnum() and text[0].isalnum() and (
                after and after.kind == "p" and not after.gap and len(after.lines) > 1 or alone and text.isupper() and len(text) > 5):
            b.kind = "h"  # set apart from what is above it, but not from what is below
        if scan and b.kind == "h" and (len(text) > 100 or len(b.lines) > 3 or len(text) > 40 and text[-1] in ".,;"):
            b.kind, b.gap = "p", True  # a quotation in large type
        if b.kind == "h" and (len(text) > 220 or not any(c.isalnum() for c in text)):
            b.kind = "p" if any(c.isalnum() for c in text) else "center"
    out: list[Block] = []
    i = 0
    while i < len(blocks):
        j = i
        while j < len(blocks) and blocks[j].kind == "p" and len(blocks[j].lines) == 1 and (j == i or not blocks[j].gap):
            j += 1
        # A last line that was broken off by hand belongs to the poem. One that begins an ordinary paragraph doesn't.
        if j - i >= 3 and not (scan and any(b.full for b in blocks[i:j])) and sum(bool(ENDS.search(b.text)) for b in blocks[i:j]) < .5 * (j - i):
            first = blocks[i]
            first.kind, first.lines = "verse", [li for b in blocks[i:j] for li in b.lines]
            out.append(first)
            i = j
        else:
            out.append(blocks[i])
            i += 1
    return out


def _kind(page: Page, kinds: dict[int, str]) -> str:
    """What becomes of a page. One without a word in it can't be text."""
    return page.kind if page.kind == "picture" and not page.segs else kinds.get(page.n, page.kind)


def flow(pdf: Pdf, kinds: dict[int, str]) -> list[Block]:
    """Every page's blocks in order, with paragraphs carried over from one page to the next."""
    out: list[Block] = []
    for page in pdf.pages:
        kind = _kind(page, kinds)
        if kind == "blank":
            continue
        if kind == "picture":
            head = next(iter(page_blocks(pdf, page)), None) if "read" not in page.reason else None
            big = head is not None and head.kind == "h" and head.size > 1.12 * pdf.body
            out.append(Block("picture", page.n, size=head.size if big else 0, title=head.text if big else ""))
            continue
        for b in page_blocks(pdf, page):
            before = next((o for o in reversed(out) if o.kind not in ("note", "side", "figure")), None)
            if b.kind == "p" and before is not None and before.kind == "p" and _goes_on(pdf, before, b):
                if b.page != before.page and all(n != b.page for _, n in before.joined):
                    before.joined.append((len(before.lines), b.page))
                before.lines += b.lines
                before.full, before.room = b.full, b.room
            else:
                out.append(b)
    return out


def _goes_on(pdf: Pdf, a: Block, b: Block) -> bool:
    if pdf.pages[b.page - 1].scan and a.page != b.page and a.lines and _unfinished(a.lines[-1], b.lines[0]) and max(a.size, b.size) < 1.15 * pdf.body:
        return True
    if a.page == b.page and b.gap or abs(a.size - b.size) > .08 * pdf.body or len(a.lines) == 0:
        return False
    if a.page == b.page and a.lines[-1].x1 > b.lines[0].x0 - 4 and a.lines[-1].y < b.lines[0].y:
        return False  # one below the other in the same column, where the line breaks have decided already
    first, ended = b.lines[0], bool(ENDS.search(a.text))
    if not b.flush and pdf.indents and b.offset < 5 * pdf.body and abs(a.offset - b.offset) > 2 or not b.flush and a.flush and len(a.lines) > 1:
        return False
    if BROKEN.search(a.text):
        return True
    if a.room > _first_word(first) + .5 * pdf.body:  # the word would have fitted, so the paragraph was over
        return not ended and first.text[:1].islower()
    return not ended or pdf.indents and b.flush


# -- writing it out ---------------------------------------------------------------------------------------

def _runs(pdf: Pdf, b: Block) -> list[list]:
    """A paragraph's text with its line ends joined. A run with no style (None) is the place where a page begins."""
    out: list[list] = []
    marks = dict(b.joined)
    for n, li in enumerate(b.lines):
        runs = [list(r) for r in li.runs]
        if out:
            before = "".join(t for s, t in out[-6:] if s is not None)
            a, z = re.search(r"([^\W\d_]+)-$", before), re.match(r"[^\W\d_]+", li.text)
            lost = re.search(r"([^\W\d_]+)$", before) if z and li.text[0].islower() and pdf.pages[b.page - 1].usable else None
            if a and z:
                x, y = a[1].casefold(), z[0].casefold()
                whole, parts = pdf.known[x + y], pdf.known[f"{x}-{y}"]
                if parts <= whole and z[0][0].islower() and (whole or x not in KEEP_HYPHEN and min(pdf.known[x], pdf.known[y]) < 2):
                    tail = next(r for r in reversed(out) if r[0] is not None)
                    tail[1] = tail[1][:-1]
            elif lost and _scan.joined(pdf.known, lost[1], z[0]):
                pass  # the machine that read the scan left the hyphen out
            elif not (before[-1:] in "\u2014-/" or CJK.match(before[-1:]) and CJK.match(li.text)):
                next(r for r in reversed(out) if r[0] is not None)[1] += " "
        if n in marks:
            out.append([None, f"page-{marks[n]}"])
        out += runs
    return out


def _html(runs: list[list], plain: bool = False) -> str:
    out = []
    for style, text in runs:
        if style is None:
            out.append(f'<span id="{text}"></span>')
            continue
        text = escape(xml_text(text), quote=False)
        for flag, tag in ((RAISED, "sup"), (ITALIC, "i"), (BOLD, "b")):
            if style & flag and text.strip() and not (plain and flag == BOLD):
                text = f"<{tag}>{text}</{tag}>"
        out.append(text)
    return re.sub(r"</(i|b)>(\s*)<\1>", r"\2", "".join(out))


def words_of(pdf: Pdf, page: Page) -> list[str]:
    """One page's text as it would be in the book, to look at."""
    return [" / ".join(li.text for li in b.lines) if b.kind == "verse" else "".join(t for s, t in _runs(pdf, b) if s is not None)
            for b in page_blocks(pdf, page) if b.lines]


def _levels(blocks: list[Block], body: float, scans: bool = False) -> None:
    if scans:  # the sizes are guesses, so they only tell a chapter from what is inside it
        for a, b in zip(blocks, [*blocks[1:], None]):
            opens = CHAPTER.match(a.text) and b and b.kind == "h" and b.size > 1.5 * body
            a.level = 1 if opens or a.size > 1.9 * body else 2 if a.size > 1.15 * body else 3
        return
    heads = [b for b in blocks if b.kind == "h" or b.title]
    sizes = Counter(round(b.size * 2) / 2 for b in heads)
    # A size used once is the book's own title. It mustn't push every chapter down a level.
    ranks = sorted((s for s, n in sizes.items() if (n > 1 or len(sizes) == 1) and s > 1.12 * body), reverse=True)
    for b in heads:
        b.level = min(3, 1 + sum(s > b.size * 1.05 for s in ranks))


def _sure(pdf: Pdf, blocks: list[Block]) -> list[Block]:
    """The headings of a scan that belong in its contents: the largest, if they read well, and those its own contents page has."""
    squash = lambda t: re.sub(r"[\W\d_]+", "", t.casefold())  # noqa: E731
    early = [(p.n, squash(" ".join(s.text for s in p.segs))) for p in pdf.pages[:max(12, len(pdf.pages) // 12)]
             if sum(bool(NUMBER.match(s.text) or LISTED.match(s.text)) for s in p.segs) >= 5]
    out, first = [], min([1 + len(pdf.pages) // 20, *(n for n, _ in early)])
    for b in blocks:
        if b.page <= first:
            continue  # the cover and the title page
        text, words = b.text or b.title, _scan.WORD.findall((b.text or b.title).casefold())
        if b.kind != "h" and not b.title or not words or text[-1] in ".,;:" or b.level > 2 or len(squash(text)) < 5 \
                or re.search(r"[<>{}$^|=~\\]|[a-z][A-Z]", text) \
                or not next(c for c in text if c.isalpha()).isupper():
            continue
        listed = any(n < b.page and squash(text) in t for n, t in early)
        if listed or CHAPTER.match(text) or b.level == 1 and sum(pdf.known[w] > 1 for w in words) >= .5 * len(words):
            out.append(b)
    return out


def _contents(pdf: Pdf, blocks: list[Block], scans: bool = False) -> list[tuple[int, str, str]]:
    """(depth, title, id) for the table of contents: the PDF's own, or else the headings."""
    squash = lambda t: re.sub(r"[\W_]+", "", t.casefold())  # noqa: E731
    heads = [b for b in blocks if b.kind == "h"]
    for n, b in enumerate(heads):
        b.id = f"h-{n + 1}"
    if pdf.outline:
        out, on, last = [], {}, 0
        for b in heads:
            on.setdefault(b.page, []).append(b)
        there = sorted({b.page for b in blocks} | {n for b in blocks for _, n in b.joined})
        for depth, title, at in pdf.outline:
            want = squash(title)
            head = next((b for b in on.get(at, ()) if (have := squash(b.text)) and (have in want or want in have)), None)
            page = next((n for n in there if n >= at), there[-1] if there else 0)
            if page < last:
                page = last  # an outline that jumps back still gets a place
            out.append((depth, title, head.id if head else f"page-{page}"))
        return out
    out, before = [], None
    sure = {id(b) for b in _sure(pdf, blocks)} if scans else ()
    for b in blocks:
        if scans and id(b) not in sure:
            before = None
        elif b.kind == "h":
            title = " ".join("".join(t for s, t in _runs(pdf, b) if s is not None).split())
            if before is not None:  # "Chapter 3" and the chapter's name under it are one entry
                out[-1] = (out[-1][0], f"{out[-1][1].rstrip(':')}: {title}"[:200], out[-1][2])
            else:
                out.append((b.level - 1, title[:200], b.id))
        elif b.title:
            out.append((b.level - 1, b.title[:200], f"page-{b.page}"))
        before = b if b.kind == "h" else None
    return out


def _picture(doc, n: int, box=None, size=SCREEN, quality=70) -> bytes:
    """A page, or a part of it, in shades of grey and without its margins. Call with the lock held."""
    page = doc[n - 1]
    try:
        w, h = page.get_size()
        if box is None:
            small = page.render(scale=min(1, 700 / max(w, h)), grayscale=True).to_pil().convert("L")
            found = ImageOps.invert(small).point(lambda v: 255 if v > 24 else 0).getbbox() or (0, 0, *small.size)
            box = (found[0] * w / small.width, found[1] * h / small.height, found[2] * w / small.width, found[3] * h / small.height)
        x0, y0, x1, y1 = max(0, box[0] - 4), max(0, box[1] - 4), min(w, box[2] + 4), min(h, box[3] + 4)
        if x1 - x0 < 8 or y1 - y0 < 8:
            x0, y0, x1, y1 = 0, 0, w, h
        scale = min(size[0] / (x1 - x0), size[1] / (y1 - y0), 4)
        image = page.render(scale=scale, grayscale=True, crop=(x0, h - y1, w - x1, y0)).to_pil().convert("L")
    finally:
        page.close()
    image.thumbnail(size, Image.LANCZOS)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=quality, optimize=True)
    return out.getvalue()


def page_picture(path: Path, n: int) -> bytes:
    with _pdf_lock:
        doc = opened(path)
        try:
            if not 1 <= n <= len(doc):
                raise QuireError("This PDF has no such page.")
            return _picture(doc, n, size=(900, 1200), quality=65)
        finally:
            doc.close()


def write(pdf: Pdf, path: Path, kinds: dict[int, str], meta, dest: Path, job=None) -> dict:
    """Write the reflowing copy as an EPUB. `kinds` has the pages the person changed."""
    blocks = flow(pdf, kinds)
    if not any(b.lines for b in blocks):
        raise QuireError("No page of this PDF would be text, so a new copy would be no better than the PDF. Turn at least one page into text.")
    _levels(blocks, pdf.body, pdf.scans(kinds))
    toc = _contents(pdf, blocks, pdf.scans(kinds))
    book, where = EpubBuilder(meta), {}
    sheets = sum(b.kind == "picture" for b in blocks)
    # Hundreds of page pictures would make a book too big to send, so they get smaller.
    size, quality = (SCREEN, 70) if sheets <= 150 else ((1072, 1448), 55)
    tops = {i for d, _, i in toc if d == 0}
    out: list[str] = []
    length = page = 0

    def close():
        nonlocal length
        if out:
            name = f"part{len(book.pages) + 1}.xhtml"
            html = "".join(out)
            where.update(dict.fromkeys(re.findall(r'id="([^"]+)"', html), name))
            book.add_page(name, f"<html><body>{html}</body></html>".encode(), css=STYLE)
            out.clear()
            length = 0
    with _pdf_lock:
        doc = opened(path)
    try:
        for n, b in enumerate(blocks):
            if job:
                job.step("Writing the new copy")
                job.progress(n / len(blocks))
            starts = b.page != page and b.page > page
            if b.id in tops and b.level < 3 or starts and f"page-{b.page}" in tops or length > 250_000 and b.kind != "note":
                close()
            anchor = f'<span id="page-{b.page}"></span>' if starts else ""
            page = max(page, b.page, *(p for _, p in b.joined))
            if b.kind in ("picture", "figure"):
                name = f"img/page-{b.page}{'' if b.kind == 'picture' else f'-{n}'}.jpg"
                with _pdf_lock:
                    data = _picture(doc, b.page, b.box or None, size, quality)
                book.add_file(name, "image/jpeg", data)
                alt, css = (f"Page {b.page} of the PDF", "sheet") if b.kind == "picture" else (f"A picture on page {b.page}", "figure")
                html = f'<div class="{css}">{anchor}<img src="{name}" alt="{alt}"/></div>'
            elif b.kind == "h":
                html = f'<h{b.level} id="{b.id}">{anchor}{_html(_runs(pdf, b), plain=True)}</h{b.level}>'
            elif b.kind == "verse":
                html = f'<p class="gap">{anchor}{"<br/>".join(_html(li.runs) for li in b.lines)}</p>'
            else:
                css = {"center": "break", "note": "note", "side": "quote"}.get(b.kind) or (
                    "quote" if b.aside else "gap" if b.gap and pdf.indents and n
                                                                          and blocks[n - 1].kind != "h" else "")
                html = f'<p{f" class={chr(34)}{css}{chr(34)}" if css else ""}>{anchor}{_html(_runs(pdf, b))}</p>'
            out.append(html)
            length += len(html)
        close()
    finally:
        with _pdf_lock:
            doc.close()
    book.toc = [(d, t, f"{where[i]}#{i}") for d, t, i in toc if i in where]
    if not book.toc:  # nothing to go by, so every 25th page gets an entry
        book.toc = [(0, f"Page {n}", f"{where[i]}#{i}") for n in range(1, len(pdf.pages) + 1, 25) if (i := f"page-{n}") in where]
    book.save(dest)
    text = sum(1 for p in pdf.pages if _kind(p, kinds) == "text")
    return {"text": text, "pictures": sheets, "chapters": len(book.toc)}
