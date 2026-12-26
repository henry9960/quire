"""PDFs that reflow, and the words in a scan."""
import io
import random
import re
import subprocess
import sys
import zipfile
from collections import Counter
from pathlib import Path

import pytest
from PIL import Image
from bench import Bench, story

from quire import booktext
from quire.epub import Epub
from quire.ideas import _copies, _reflow, _scan
from quire.ideas._spelling import Speller
from quire.meta import Meta

WHO = "Marit Oskar Ferris Anna Tobias Hedda Pell Ines Jonah Solveig".split()
THING = "lantern kettle ledger oar compass anchor violin mirror ladder saddle candle parcel barrel bucket hammer basket trunk spade".split()
PLACE = "harbour chapel orchard lighthouse bakery quarry station cellar bridge meadow attic mill jetty courtyard stable library".split()
SKY = "storm fog snow thunder frost drizzle dusk sunrise gale hail".split()


MORE = "copper brass wooden silver broken painted heavy narrow crooked rusty velvet tin borrowed stolen folded frozen dented polished striped woollen".split()


def tale(chapters=8, paras=14, seed=4, other=False):
    """A made-up novel. `other` tells the same things in other words, as a second translator would."""
    r, out = random.Random(seed), []
    ways = [("{a} carried the {x} {t} down to the {p} while the {s} gathered over {q}.",
             "Long before any {s} arrived, that {x} {t} reached our {p} with {a}, and {q} waited."),
            ("At the {p} {a} found a {x} {t}, and {q} watched the {s} pass.",
             "Not before the {s} ended could {a} face the {t}, so {x}, which was all our {p} held."),
            ("\u201cWho left a {x} {t} here?\u201d asked {a}, for the {s} had reached the {p}.",
             "The {p} lay under {s} by then. {a} wondered aloud whose {x} {t} this might be."),
            ("{a} dreamed of the {p} again, of {s} and of one {x} {t}.",
             "Once more {p} and {s} came to {a} in sleep, and a single {t}, {x} as ever.")]
    for c in range(chapters):
        mine = [r.sample(k, 4) for k in (WHO, THING, PLACE, SKY, MORE)]  # what this chapter is about
        lines = [" ".join(r.choice(ways)[other].format(**{k: r.choice(v) for k, v in zip("atpsxq", [*mine, WHO])}) for _ in range(3))
                 for _ in range(paras)]
        out.append((f"Chapter {c + 1}", lines))
    return out


@pytest.fixture
def bench(tmp_path):
    b = Bench(tmp_path, on=("pdf",))
    b.web = b.client()

    def ask(method, path, **more):
        """A request that starts some work. Returns the work's result."""
        job = b.s.jobs.get(getattr(b.web, method)(path, expect=202, **more)["job"]["id"])
        return b.done(job)[0]
    b.ask = ask
    yield b
    b.close()


def manual(seed, chapters=12):
    """A repair manual, which says nearly the same thing again and again."""
    r, part = random.Random(seed), "valve pump filter gasket sensor relay switch bearing coupling manifold nozzle gauge".split()
    return [(f"Section {c + 1}", [f"Step {i + 1}. Remove the {r.choice(part)} and place it on a clean surface. Check the {r.choice(part)} for wear "
                                  f"before you go on. If the {r.choice(part)} is damaged, replace it with a new one." for i in range(25)])
            for c in range(chapters)]


def prose(seed, small="the a of and to in was he she it that his her with for on as at had but not".split(), chapters=8):
    """Made-up words with a real language's small ones between them."""
    r = random.Random(seed)
    made = ["".join(r.choice(["ba", "lo", "mi", "ter", "san", "quo", "den", "ri", "fal", "mor"]) for _ in range(r.randint(2, 4))) for _ in range(900)]
    return [(f"Chapter {c + 1}", [" ".join(r.choice(small if r.random() < .45 else made) for _ in range(50)) + "." for _ in range(15)])
            for c in range(chapters)]


WORDS = set("""a the and of to in you if we is it that manager managers customer performance bring brings brought smoothness invaluable customers talent people they
    good man goodman her his own top at on i or""".split())


def unstuck(*lines, real=lambda w: w.casefold() in WORDS):
    book = "the manager and the people of the customer bring talent to a good performance if they own that and you top it in her or his"
    page = _reflow.Page(1, 600, 800, segs=[_reflow.Seg(0, 1, i, 10, [[0, t]]) for i, t in enumerate([book] * 150 + list(lines))])
    _scan.unstick([page], real)
    assert all(s.text == book for s in page.segs[:150])
    return [s.text for s in page.segs[150:]]


def test_words_read_as_one():
    assert unstuck("x ofthe managersand, Ifyou bringthetalent. x") == ["x of the managers and, If you bring the talent. x"]
    assert unstuck("x \ufb00 Bringthe ofa ofGreat x", real=lambda w: w.casefold() in WORDS | {"great"}) == ["x ff Bring the of a of Great x"]
    assert unstuck("x andinvaluable ofsmoothness x") == ["x and invaluable of smoothness x"]  # rare words stay whole
    assert unstuck("x the man ager x", "x good man x") == ["x the manager x", "x good man x"]
    assert unstuck("x litde x chmb x", real=lambda w: w in WORDS | {"little", "climb"}) == ["x little x climb x"]
    assert unstuck("x manager,and people.They x") == ["x manager, and people. They x"]


def test_words_that_are_left_alone():
    for line in ("x Peopleson OFTHE x", "x zyxthe thezyx x", "x see www.people.good or a.people@customer.good x", "x goodman x"):
        assert unstuck(line) == [line]
    assert unstuck("x the perfor-", "ofthe x ofthe x") == ["x the perfor-", "ofthe x of the x"]  # half of a broken word at a line's start
    page = _reflow.Page(1, 600, 800, segs=[_reflow.Seg(0, 1, 0, 10, [[0, "ofthe manager"]])])
    assert _scan.unstick([page], lambda w: w in WORDS) == 0 and page.segs[0].text == "ofthe manager"  # too short to know its words by


def test_windows_knows_its_words():
    with Speller() as real:
        if real is None:
            pytest.skip("no English spell checker here")
        assert real("the") and real("colour") and real("color") and not real("ofthe") and not real("managerand")


def test_a_failed_change_loses_nothing(bench, monkeypatch):
    path = story(bench.tmp / "a.epub", tale(2))
    book = bench.add(path)
    real = bench.lib.add_format

    def half(book_id, source, fmt, *more):
        real(book_id, source, fmt, *more)
        raise OSError(28, "No space left")
    monkeypatch.setattr(bench.lib, "add_format", half)
    with pytest.raises(Exception, match="Nothing was lost"):
        _copies.put(bench.lib, book, [(story(bench.tmp / "b.epub", tale(1)), "epub", False, False)], set())
    assert bench.lib.file(book, "epub").read_bytes() == path.read_bytes() and not bench.lib.trash_list()


# -- PDFs that reflow ------------------------------------------------------------------------------

def write_pdf(path, pages, outline=(), rotate=(), wide=420, high=595, notes=None):
    """A PDF from drawing instructions. A page is a list of (x, y from the top, size, text[, font]), or raw bytes to draw.
    Fonts: F Courier, B bold, I italic, M one for formulas, U one whose z can't be read. /Scan is a grey picture. notes={page: a kind of annotation} puts a black one on it."""
    objects = [b"", b"", b"<</Type/Font/Subtype/Type1/BaseFont/Courier/Encoding/WinAnsiEncoding>>",
               b"<</Type/Font/Subtype/Type1/BaseFont/Courier-Bold/Encoding/WinAnsiEncoding>>",
               b"<</Type/Font/Subtype/Type1/BaseFont/Courier-Oblique/Encoding/WinAnsiEncoding>>", b"<</Type/Font/Subtype/Type1/BaseFont/CMMI10>>",
               b"<</Type/XObject/Subtype/Image/Width 2/Height 2/ColorSpace/DeviceGray/BitsPerComponent 8/Length 4>>stream\n\x10\x90\xc0\x40\nendstream",
               b"<</Type/Font/Subtype/Type1/BaseFont/Courier/Encoding<</Type/Encoding/BaseEncoding/WinAnsiEncoding/Differences[122/uniE001]>>>>",
               b"<</Type/XObject/Subtype/Form/BBox[0 0 200 40]/Length 18>>stream\n0 0 200 40 re f    \nendstream"]
    kids = []
    for n, page in enumerate(pages):
        draw = b""
        for item in page:
            if isinstance(item, bytes):
                draw += item + b"\n"
                continue
            x, y, size, text, font = (*item, "F")[:5]
            shown = text.encode("cp1252").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
            draw += f"BT /{font} {size} Tf 1 0 0 1 {x:.2f} {high - y:.2f} Tm (".encode() + shown + b") Tj ET\n"
        objects.append(f"<</Length {len(draw)}>>stream\n".encode() + draw + b"\nendstream")
        note = f"/Annots[<</Type/Annot/Subtype/{notes[n]}/FT/Tx/T(a)/Rect[50 460 250 500]/F 4/AP<</N 9 0 R>>>>]" if n in (notes or {}) else ""
        objects.append(f"<</Type/Page/Parent 2 0 R{note}/MediaBox[0 0 {wide} {high}]/Rotate {90 if n in rotate else 0}/Contents {len(objects)} 0 R"
                       "/Resources<</Font<</F 3 0 R/B 4 0 R/I 5 0 R/M 6 0 R/U 8 0 R>>/XObject<</Scan 7 0 R>>>>>>".encode())
        kids.append(len(objects))
    root = "<</Type/Catalog/Pages 2 0 R" + ("/AcroForm<</Fields[]>>" if "Widget" in (notes or {}).values() else "")
    if outline:
        first = len(objects) + 2
        root += f"/Outlines {first - 1} 0 R"
        objects.append(f"<</Type/Outlines/First {first} 0 R/Last {first + len(outline) - 1} 0 R/Count {len(outline)}>>".encode())
        for i, (title, page) in enumerate(outline):
            near = (f"/Prev {first + i - 1} 0 R" if i else "") + (f"/Next {first + i + 1} 0 R" if i + 1 < len(outline) else "")
            objects.append(f"<</Title({title})/Parent {first - 1} 0 R/Dest[{kids[page - 1]} 0 R/Fit]{near}>>".encode())
    objects[0], objects[1] = (root + ">>").encode(), f"<</Type/Pages/Kids[{' '.join(f'{k} 0 R' for k in kids)}]/Count {len(kids)}>>".encode()
    out, places = b"%PDF-1.4\n", []
    for i, body in enumerate(objects):
        places.append(len(out))
        out += f"{i + 1} 0 obj".encode() + body + b"\nendobj\n"
    table = "".join(f"{p:010} 00000 n \n" for p in places)
    path.write_bytes(out + f"xref\n0 {len(places) + 1}\n0000000000 65535 f \n{table}trailer<</Size {len(places) + 1}/Root 1 0 R>>\nstartxref\n{len(out)}\n%%EOF".encode())
    return path


def set_lines(paras, x=50, y=60, chars=50, size=10, step=13, indent=2, hyphens=True):
    """Paragraphs set in lines of `chars` letters, as [(x, y, size, text)], breaking long words with a hyphen."""
    out, wide = [], size * .6
    for para in paras:
        line, start = " " * indent, True
        for word in para.split(" "):
            while len(line) + len(word) > chars:
                room = chars - len(line) - 1
                if hyphens and len(word) >= 9 and room >= 4 and len(word) - room >= 3 and word.isalpha():
                    line, word = line + word[:room] + "-", word[room:]
                out.append((x + (indent * wide if start else 0), y, size, line.strip()))
                y, line, start = y + step, "", False
            line += word + " "
        if line.strip():
            out.append((x + (indent * wide if start else 0), y, size, line.strip()))
            y += step
    return out


def paged(paras, per=34, head="THE LAMP ROOM", first=1, **how):
    """Those paragraphs as whole pages, with a running header and page numbers."""
    lines, out = set_lines(paras, y=0, **how), []
    for i in range(0, len(lines), per):
        out.append([(170, 34, 9, head)] + [(x, 60 + k * 13, s, t) for k, (x, _, s, t) in enumerate(lines[i:i + per])] + [(208, 560, 9,
                                                                                                                          str(first + i // per))])
    return out


def reflowed(path, kinds=None):
    pdf = _reflow.analyse(path)
    return pdf, [("".join(t for s, t in _reflow._runs(pdf, b) if s is not None), b.kind, b.page) for b in _reflow.flow(pdf, kinds or {})]


def paras_of(n=26, seed=7):
    return [p for _, lines in tale(4, 8, seed=seed) for p in lines][:n]


def test_paragraphs_across_lines_and_pages(tmp_path):
    paras = [p.replace("carried", "extraordinarily carried", 1) for p in paras_of()]
    path = write_pdf(tmp_path / "a.pdf", paged(paras))
    pdf, blocks = reflowed(path)
    assert pdf.summary()["text"] == len(pdf.pages) > 4 and not pdf.summary()["pictures"] and pdf.indents
    assert any(line.text.endswith("-") for p in pdf.pages for r in p.regions for line in r)  # words were broken
    assert [t for t, _, _ in blocks] == paras  # word for word: no headers, page numbers or hyphens left, nothing cut at a page's end


def test_two_columns_headings_and_notes(tmp_path):
    a, b = paras_of(8), paras_of(8, seed=8)
    how = {"chars": 28, "size": 8, "step": 11, "hyphens": False}
    left, right = set_lines(a, x=40, y=90, **how)[:40], set_lines(b, x=212, y=90, **how)[:36]
    page = [(120, 50, 18, "The Two Shores"), *left, *right, (212, 500, 6, "1 A chapel is meant, not a church."), (212, 508, 6, "2 See the ledger.")]
    _, blocks = reflowed(write_pdf(tmp_path / "two.pdf", [page, page[1:-2]]))
    assert blocks[0][:2] == ("The Two Shores", "h")
    text = [t for t, _, p in blocks if p == 1]
    assert text[1:4] == a[:3] and b[0] in " ".join(text) and " ".join(text).index(a[2]) < " ".join(text).index(b[1])
    assert [t for t, k, _ in blocks if k == "note"] == ["1 A chapel is meant, not a church.", "2 See the ledger."]


def test_pages_that_stay_pictures(tmp_path):
    lines = set_lines(paras_of(12))
    table = [(50 + c * 110, 300 + r * 14, 10, t) for r, row in enumerate([("Boat", "Crew", "Year"), ("Marit", "4", "1907"), ("Oskar", "6", "1911"),
                                                                          ("Anna", "2", "1920")]) for c, t in enumerate(row)]
    grid = b" ".join(b"50 %d m 350 %d l S" % (y, y) for y in range(200, 280, 20)) + b" 50 200 m 50 260 l S 350 200 m 350 260 l S"
    scan, small = b"q 420 0 0 595 0 0 cm /Scan Do Q", b"q 120 0 0 90 150 300 cm /Scan Do Q"
    contents = [(60, 100 + i * 16, 10, name + " " + "." * (40 - len(name)) + f" {i * 9 + 3}") for i, name in enumerate(("The Harbour", "The Orchard",
                                                                                                                        "The Quarry", "The Mill"))]
    spread = [x for i, name in enumerate(("The Harbour", "The Orchard", "The Quarry", "The Mill")) for x in ((60, 200 + i * 16, 10, name),
                                                                                                             (340, 200 + i * 16, 10, str(i * 9 + 3)))]
    pages = [lines[:25], lines[:12] + table, [scan], [scan, b"BT 3 Tr ET",
                                                      *[b"BT 3 Tr /F 10 Tf 50 %d Td (words under the scan) Tj ET" % (500 - i * 12)
                                                        for i in range(9)]],
             lines[:10] + [(60, 300, 12, "abcdefxyzuvw=mnopq", "M")], [], lines[:9] + [grid], [small, *lines[30:42]], [scan, *lines[:3]],
             contents + spread,
             [b"BT /F 10 Tf 0 1 -1 0 %d 80 Tm (a long line that runs up the side of the page) Tj ET" % (200 + i * 14) for i in range(9)]]
    pdf, blocks = reflowed(write_pdf(tmp_path / "odd.pdf", pages))
    why = {p["n"]: p["reason"] for p in pdf.summary()["pictures"]}
    assert why == {2: "It has a table.", 3: "It's a scan.", 4: "It's a scan.", 5: "It has formulas.", 7: "It has a table or a chart.",
                   9: "It's mostly a picture.", 11: "Its text runs sideways."}
    assert pdf.summary()["blank"] == 1 and [p["words"] for p in pdf.summary()["pictures"]] == [True, False, True, True, True, True, True]
    assert [p for _, k, p in blocks if k == "picture"] == sorted(why) and [p for _, k, p in blocks if k == "figure"] == [8]
    lines[:0] = [(50, 40, 18, "A Chapter With a Table")]
    pdf = _reflow.analyse(write_pdf(tmp_path / "head.pdf", [[(50, 40, 18, "A Plain Chapter"), *lines[1:20]], lines[:12] + table, lines[1:20]]))
    _reflow.write(pdf, tmp_path / "head.pdf", {}, Meta(title="x"), tmp_path / "head.epub")
    assert [c.title for c in booktext.read(tmp_path / "head.epub", "epub").chapters] == ["A Plain Chapter", "A Chapter With a Table"]
    _, flipped = reflowed(tmp_path / "odd.pdf", {4: "text", 1: "picture"})
    assert ("", "picture", 1) in flipped and any("words under the scan" in t for t, _, p in flipped if p == 4)


def fixed_lines(seed, n, wide):
    """Lines of made-up words, each exactly as wide as the column."""
    r, out = random.Random(seed), []
    for _ in range(n):
        line = ""
        while len(line) < wide - 9:
            line += "".join(r.choice("bdfglmnprst") + r.choice("aeiou") for _ in range(r.randint(1, 4))) + " "
        out.append(line + ("lamonitaruse" * 3)[:wide - len(line)])
    return out


@pytest.mark.parametrize("gutter", [9, 12, 18])
def test_columns_under_a_wide_summary(tmp_path, gutter):
    wide, left, right = fixed_lines(1, 14, 63), fixed_lines(2, 10, 29), fixed_lines(3, 10, 29)
    page = [(40, 60 + i * 11, 9, t) for i, t in enumerate(wide)] + [(x, 230 + i * 11, 9, t) for x, side in ((40, left), (196.6 + gutter, right))
                                                                    for i, t in enumerate(side)]
    _, blocks = reflowed(write_pdf(tmp_path / "paper.pdf", [page]))
    text = " ".join(t for t, _, _ in blocks)
    assert text.index(" ".join(wide)) < text.index(" ".join(left)) < text.index(" ".join(right))


def test_nothing_goes_missing_without_a_word(tmp_path):
    paras = paras_of(20)
    stamp = b"BT /F 14 Tf 0 1 -1 0 30 180 Tm (Printed for the Lamp Society) Tj ET"
    chart = (b"100 300 60 30 re S 250 300 60 30 re S 100 220 60 30 re S 250 220 60 30 re S 160 315 m 250 315 l S 130 300 m 130 250 l S "
             b"280 300 m 280 250 l S 160 235 m 250 235 l S")
    pages = [[*set_lines(paras[:9]), stamp], [*set_lines(paras[9:13]), chart], [*set_lines(paras[13:16]), b"q 100 0 0 20 150 100 cm /Scan Do Q"],
             [(50, 60, 10, "The ozice was zull and the zirst man left it.", "U")], [(50, 60 + i * 30, 10, "z", "U") for i in range(8)]
             + [(62, 60 + i * 30, 10, "A thing to bring along on the boat") for i in range(8)], [], [], [b"q 420 0 0 595 0 0 cm /Scan Do Q"]]
    path = write_pdf(tmp_path / "a.pdf", pages, notes={5: "Widget", 6: "Link"})
    pdf, blocks = reflowed(path, {8: "text"})
    assert [t for t, k, p in blocks if p == 1 and k != "note"] == paras[:9]  # the stamp in the margin isn't mixed into the lines
    assert [t for t, k, p in blocks if p == 1 and k == "note"] == ["Printed for the Lamp Society"]
    assert {p.n: p.reason for p in pdf.pages if p.kind == "picture"} == {2: "It has a drawing or a chart.", 4: "Its letters can't be read as text.",
                                                                         6: "It was filled in or written on.", 8: "It's a scan."}
    assert pdf.pages[6].kind == "blank" and [k for _, k, p in blocks if p == 3][-1] == "figure"
    assert [k for _, k, p in blocks if p == 8] == ["picture"]  # a page without words can't be turned into text
    with Image.open(io.BytesIO(_reflow.page_picture(path, 6))) as im:
        assert im.getextrema()[0] == 0  # what was filled in is in the picture


def test_titles_at_the_top_of_every_page_stay(tmp_path):
    names = ["The Heron", "Rain at Noon", "Her Old Boots", "A Letter", "Salt", "Winter Ferry", "The Good Knife", "Ashore"]
    line = lambda k, i: " ".join(random.Random(k * 50 + i).sample(PLACE, 4))  # noqa: E731
    poems = [[(50, 60, 10, name), *[(50, 95 + i * 13, 10, line(k, i)) for i in range(5)]] for k, name in enumerate(names)]
    _, blocks = reflowed(write_pdf(tmp_path / "poems.pdf", poems))
    text = " ".join(t for t, _, _ in blocks)
    assert all(name in text for name in names)
    heads = [[(50, 60, 10, names[k // 2]), *page[1:]] for k, page in enumerate(poems)]  # but a chapter's name on each of its pages goes
    _, blocks = reflowed(write_pdf(tmp_path / "heads.pdf", heads))
    assert not any(name in " ".join(t for t, _, _ in blocks) for name in names[:4])


def test_a_long_pdf_can_be_stopped_and_lets_others_in(bench, monkeypatch):
    path = write_pdf(bench.tmp / "long.pdf", paged(paras_of(26) * 20))
    book, small = bench.add(path), write_pdf(bench.tmp / "small.pdf", paged(paras_of(3)))
    reached, real = [], _reflow._read

    def reading(raw, doc, n):
        reached.append(n)
        if n == 3:
            job.cancel()
        return real(raw, doc, n)
    monkeypatch.setattr(_reflow, "_read", reading)
    job = bench.s.jobs.start("lookup", "x", "x", 1, lambda job: _reflow.analyse(path, job))
    bench.done()
    assert job.state == "cancelled" and len(reached) <= 5
    assert booktext.read(small, "pdf").passages and not _reflow._pdf_lock.locked()  # nobody waits for ever
    assert [f["format"] for f in bench.lib.book(book)["formats"]] == ["pdf"]


def as_scanned(pages, seed=3, hyphen="\u00ac"):
    """Those pages as a scanner's software writes them: a photograph with hidden words, whose sizes and places wobble, and another sign for a hyphen."""
    r, out = random.Random(seed), []
    for page in pages:
        out.append([b"q 420 0 0 595 0 0 cm /Scan Do Q", b"3 Tr"])
        for x, y, size, text in page:
            much = r.uniform(.84, 1.14)  # the letters are stretched, so that each line is still as long as in the photograph
            out[-1] += [f"{100 / much:.1f} Tz".encode(), (x + r.uniform(-.6, .6), y + r.uniform(-.4, .4), size * much, re.sub("(?<=[a-z])-$", hyphen, text))]
    return out


def a_scan(tmp_path, hyphen="\u00ac"):
    """(path, paragraphs) of a scanned book: a cover, two chapters, a note in the margin, a page of signs, a table and a page with three words."""
    paras = [p.replace("carried", "extraordinarily carried", 1) for p in paras_of(30)] + ["He carried it extraordinarily far, and extraordinarily well."]
    pages = paged(paras, chars=44)
    pages[0] = [(170, 60, 10, "CHAPTER 1"), (90, 100, 24, "The First Lamp")] + [(x, y + 80, s, t) for x, y, s, t in pages[0][1:-1]]
    for page in pages[1:]:  # the title is read a little differently each time
        page[0] = (*page[0][:3], random.Random(len(str(page))).choice(["THE LAMP ROOM", "THE LAMPROOM", "THE LARNP ROOM"]))
    pages[2] += [(354, 150 + 15 * i, 10, t) for i, t in enumerate(["A lamp is", "not a toy,", "he said."])]
    signs = [(50, 60 + 14 * i, 10, "s~^=<>r~ |ooa^*^ ~*#+= the lamp ^^a?ou") for i in range(12)]
    table = [(x, 60 + 15 * i, 10, t) for i in range(8) for x, t in ((50, "The lamp men"), (200, "June 1902"), (320, "14 lamps"))]
    return write_pdf(tmp_path / "scan.pdf", as_scanned([[(80, 200, 30, "THE LAMP ROOM")], *pages, signs, table, [(150, 200, 10, "For my sister")]], hyphen=hyphen),
                     outline=[("2011_11_28_14_10_02", 1), ("2011_11_28_14_11_03", 3)]), paras, len(pages)


def test_a_scan_with_words_in_it(tmp_path):
    path, paras, n = a_scan(tmp_path)
    pdf = _reflow.analyse(path)
    r = pdf.summary()
    assert (r["text"], r["scan"]) == (0, list(range(2, n + 2))) and not pdf.outline  # a choice, which nobody has made yet
    assert [p["reason"] for p in r["pictures"]][-3:] == ["It's a scan, and its words make no sense.", "It's a scan with a table.", "It's a scan with few words."]
    kinds = dict.fromkeys(r["scan"], "text")
    blocks = _reflow.flow(pdf, kinds)
    text = lambda b: "".join(t for s, t in _reflow._runs(pdf, b) if s is not None)  # noqa: E731
    assert [text(b) for b in blocks if b.kind == "p"] == paras  # no running title, no page number, nothing split and nothing lost
    assert [text(b) for b in blocks if b.kind == "side"] == ["A lamp is not a toy, he said."]
    _reflow._levels(blocks, pdf.body, True)
    assert [(d, t) for d, t, _ in _reflow._contents(pdf, blocks, True)] == [(0, "CHAPTER 1: The First Lamp")]


def test_a_scan_that_lost_its_hyphens(tmp_path):
    path, paras, _ = a_scan(tmp_path, hyphen="")
    pdf = _reflow.analyse(path)
    said = ["".join(t for s, t in _reflow._runs(pdf, b) if s is not None) for b in _reflow.flow(pdf, dict.fromkeys(pdf.summary()["scan"], "text")) if b.kind == "p"]
    assert [p.replace(" ", "") for p in said] == [p.replace(" ", "") for p in paras]
    ends = {li.text.split()[-1] for p in pdf.pages for region in p.regions for li in region}
    assert any("extraordinarily".startswith(e) and len(e) > 3 for e in ends) and " ".join(said).count("extraordinarily") == " ".join(paras).count("extraordinarily")
    known = Counter({"manager": 9, "man": 40, "together": 60, "today": 30, "to": 900, "day": 60, "ager": 1})
    assert _scan.joined(known, "man", "ager") and _scan.joined(known, "To", "gether")
    assert not _scan.joined(known, "to", "day") and not _scan.joined(known, "opin", "ion")  # two words of their own, and one never seen whole


def test_choosing_the_text_of_a_scan(bench):
    path, paras, n = a_scan(bench.tmp)
    book = bench.add(path)
    r = bench.ask("post", f"/api/ideas/pdf/{book}/look", json={})
    assert r["scan"] == list(range(2, n + 2)) and paras[0] in bench.web.get(f"/api/ideas/pdf/{book}/page/2")["text"]
    made = bench.ask("post", f"/api/ideas/pdf/{book}/make", json={"seen": r["seen"], "kinds": {**{str(i): "text" for i in r["scan"]}, "3": "picture"}})
    assert (made["text"], made["pictures"]) == (n - 1, 5)
    assert paras[0] in [p.text for p in bench.s.text(book).passages]


def test_a_turned_page_reads_the_right_way(tmp_path):
    paras = paras_of(3)
    turned = [b"BT /F 10 Tf 0 1 -1 0 %.1f %.1f Tm (%s) Tj ET" % (y, x, t.encode("cp1252").replace(b"(", b"\\(")) for x, y, _, t in set_lines(paras,
                                                                                                                                             chars=60)]
    pdf, blocks = reflowed(write_pdf(tmp_path / "turned.pdf", [turned], rotate=(0,)))
    assert not pdf.summary()["pictures"] and [t for t, _, _ in blocks] == paras


def test_hyphens_that_belong(tmp_path):
    lines = ["The well-known lamp and the well-", "known boat, a self-", "taught man of forty-", "two years, an extra-",
             "ordinary extraordinary day in Baden-", "Baden, he said, and then he waited"]
    _, blocks = reflowed(write_pdf(tmp_path / "h.pdf", [[(50, 60 + i * 13, 10, t) for i, t in enumerate(lines)]]))
    text = " ".join(t for t, _, _ in blocks)
    for word in ("the well-known boat", "self-taught", "forty-two", "extraordinary extraordinary", "Baden-Baden"):
        assert word in text, text


def test_pdf_from_book_to_kindle(bench):
    paras = paras_of(28)
    chapters = [[(50, 60, 18, "The First Lamp"), *[(x, y + 40, s, t) for x, y, s, t in set_lines(paras[:4])]], *paged(paras[4:16], first=2),
                [(50, 60, 18, "The Last Lamp"), *[(x, y + 40, s, t) for x, y, s, t in set_lines(paras[16:20])]],
                [b"q 420 0 0 595 0 0 cm /Scan Do Q"], *paged(paras[20:], first=9)]
    last = next(i for i, p in enumerate(chapters) if p[0][3:] == ("The Last Lamp",)) + 1
    path = write_pdf(bench.tmp / "lamps.pdf", chapters, outline=[("The First Lamp", 1), ("The Last Lamp", last), ("A picture", last + 1)])
    book = bench.add(path)
    bench.lib.update(book, {"title": "Two Lamps", "authors": ["Ada Quill"]})
    r = bench.ask("post", f"/api/ideas/pdf/{book}/look", json={})
    assert (r["pages"], r["text"], r["blank"], [p["n"] for p in r["pictures"]]) == (len(chapters), len(chapters) - 1, 0, [last + 1])
    seen = bench.web.get(f"/api/ideas/pdf/{book}/page/2")
    assert seen["kind"] == "text" and seen["picture"].startswith("data:image/jpeg;base64,/9j/") and " ".join(paras[4].split()[:6]) in " ".join(seen["text"])
    bench.web.get(f"/api/ideas/pdf/{book}/page/999", expect=400)
    assert [f["format"] for f in bench.lib.book(book)["formats"]] == ["pdf"]  # looking changes nothing

    made = bench.ask("post", f"/api/ideas/pdf/{book}/make", json={"seen": r["seen"], "kinds": {"3": "picture"}})
    assert made["pictures"] == 2 and made["chapters"] == 3
    have = {f["format"]: f["made"] for f in bench.lib.book(book)["formats"]}
    assert have == {"pdf": False, "epub": True} and bench.lib.file(book, "pdf").read_bytes() == path.read_bytes()
    text = bench.s.text(book)
    assert [c.title for c in text.chapters] == ["The First Lamp", "The Last Lamp", "A picture"]
    whole = [p.text for p in text.passages]
    assert paras[0] in whole and paras[17] in whole and paras[-1] in whole and "THE LAMP ROOM" not in " ".join(whole)
    with Epub(bench.lib.file(book, "epub")) as epub:
        with zipfile.ZipFile(bench.lib.file(book, "epub")) as z:
            pictures = [n for n in z.namelist() if "/img/" in n]
        assert len(pictures) == 2
        with Image.open(io.BytesIO(epub.read(pictures[0]))) as im:
            assert im.mode == "L" and im.width <= 1264 and im.height <= 1680 and max(im.width / 1264, im.height / 1680) > .9
    bench.send(book)
    assert bench.file_of(book).suffix != ".pdf" and " ".join(paras[17].split()[:6]) in bench.shown(bench.file_of(book))

    again = bench.ask("post", f"/api/ideas/pdf/{book}/make", json={"seen": r["seen"], "kinds": {}})  # made again, it replaces the first try
    assert again["pictures"] == 1 and len(bench.lib.book(book)["formats"]) == 2
    bench.web.post(f"/api/ideas/pdf/{book}/make", json={"seen": "other"}, expect=400)
    bench.web.post(f"/api/ideas/pdf/{book}/make", json={"seen": r["seen"], "kinds": {"x": "text"}}, expect=400)


def test_pdf_refusals(bench):
    def fails(book, path="look", **body):
        job = bench.s.jobs.get(bench.web.post(f"/api/ideas/pdf/{book}/{path}", expect=202, json=body)["job"]["id"])
        bench.done()
        assert job.state == "failed", job.state
        return job.error
    epub = bench.add(story(bench.tmp / "a.epub", tale(1)))
    bench.web.post(f"/api/ideas/pdf/{epub}/look", json={}, expect=400)
    scans = bench.add(write_pdf(bench.tmp / "scan.pdf", [[b"q 420 0 0 595 0 0 cm /Scan Do Q"]] * 3))
    r = bench.ask("post", f"/api/ideas/pdf/{scans}/look", json={})
    assert r["text"] == 0 and "no better than the PDF" in fails(scans, "make", seen=r["seen"], kinds={})
    assert [f["format"] for f in bench.lib.book(scans)["formats"]] == ["pdf"]
    bench.lib.add_format(scans, bench.tmp / "a.epub", "epub")
    assert "already has a file that reflows" in bench.web.post(f"/api/ideas/pdf/{scans}/look", json={}, expect=400)["error"]
    bench.web.post("/api/ideas/pdf/999/look", json={}, expect=400)
    assert not list(bench.s.cache.glob("*.reflow"))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize("mode", [0, 2])
def test_the_spell_checker_on_any_kind_of_thread(mode):
    """In a program of its own, because the failure this looks for ends the program."""
    code = f"""
import ctypes, threading
from quire.ideas._spelling import Speller
done = []
def work():
    ctypes.windll.ole32.CoInitializeEx(None, {mode})
    for _ in range(5):
        with Speller() as real:
            done.append(real and (real("lantern"), real("lanternofthe")))
work()
threads = [threading.Thread(target=work) for _ in range(3)]
[t.start() for t in threads]
[t.join(60) for t in threads]
assert len(done) == 20 and set(done) in ({{None}}, {{(True, False)}}), done
"""
    r = subprocess.run([sys.executable, "-B", "-c", code], cwd=Path(__file__).parents[1], capture_output=True, text=True, timeout=100)
    assert r.returncode == 0, r.stderr[-1500:]
