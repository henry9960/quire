"""Looking after your books: comparing copies, swapping one in, correcting typos, and PDFs that reflow."""
import io
import random
import os
import re
import sqlite3
import zipfile
from collections import Counter
from pathlib import Path

import pytest
from PIL import Image
from bench import Bench, story
from helpers import png

from quire import booktext
from quire.epub import Epub, parse_html
from quire.ideas import _copies, _reflow, _scan, typo
from quire.ideas._spelling import Speller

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


def scanned(chapters, every=6, seed=1):
    """The same text with the mistakes a scanner makes."""
    r, out = random.Random(seed), []
    for name, lines in chapters:
        bad = []
        for line in lines:
            words = line.split(" ")
            for i, w in enumerate(words):
                if len(w) > 3 and r.random() < 1 / every / 3:
                    words[i] = w.replace("m", "rn", 1) if "m" in w else f"{w[:3]}- {w[3:]}" if len(w) > 6 and w.isalpha() else w.replace("l", "1", 1)
            bad.append(" ".join(words))
        out.append((name, bad))
    return out


@pytest.fixture
def bench(tmp_path):
    b = Bench(tmp_path, on=("compare", "swap", "typo", "pdf"))
    b.web = b.client()

    def ask(method, path, **more):
        """A request that starts some work. Returns the work's result."""
        job = b.s.jobs.get(getattr(b.web, method)(path, expect=202, **more)["job"]["id"])
        return b.done(job)[0]
    b.ask = ask
    yield b
    b.close()


def upload(path):
    return {"data": {"file": (io.BytesIO(Path(path).read_bytes()), Path(path).name)}, "content_type": "multipart/form-data"}


def with_pictures(path, n, lose=()):
    """Add n pictures to an EPUB from story(), leaving out the files of some."""
    spare = path.with_suffix(".tmp")
    with zipfile.ZipFile(path) as old, zipfile.ZipFile(spare, "w") as new:
        for name in old.namelist():
            data = old.read(name)
            if name.endswith("ch0.xhtml"):
                data = data.replace(b"</body>", "".join(f'<p><img src="img/p{i}.png" alt=""/></p>' for i in range(n)).encode() + b"</body>")
            if name.endswith(".opf"):
                data = data.replace(b"</manifest>", "".join(f'<item id="i{i}" href="img/p{i}.png" media-type="image/png"/>' for i in range(n)
                                                            if i not in lose).encode() + b"</manifest>")
            new.writestr(name, data)
        for i in set(range(n)) - set(lose):
            new.writestr(f"OEBPS/img/p{i}.png", png(size=(40 + i, 40)))
    spare.replace(path)
    return path


# -- Which copy is better? ---------------------------------------------------------------------

def test_compare_a_poor_copy(bench):
    good, text = with_pictures(story(bench.tmp / "good.epub", tale()), 4), tale()
    bad = [(f"Part {i}", lines) for i, (_, lines) in enumerate(scanned(text)) if i not in (2, 5)]  # other titles, two chapters gone
    a = bench.add(good)
    r = bench.ask("post", f"/api/ideas/compare/{a}/file", **upload(story(bench.tmp / "bad.epub", bad)))["report"]
    said = [f["text"] for f in r["findings"]]
    assert r["relation"] == "same" and r["verdict"]["better"] == "a"
    assert r["verdict"]["text"].startswith("Your copy is better, because it has 2 chapters the other lacks"), r["verdict"]
    assert said[0] == "The file you chose lacks 2 chapters that your copy has."
    assert [i.split(" (")[0] for i in r["findings"][0]["items"]] == ["Chapter 3", "Chapter 6"]
    assert any("has no pictures. Your copy has 4." in t for t in said) and any("more scanning errors" in t for t in said)
    errors = r["b"]["errors"]
    assert errors["rate"] > 20 and len(errors["examples"]) == 3 and r["a"]["errors"]["count"] == 0
    assert {e["kind"] for e in errors["examples"]} >= {"Letters mixed up", "A stray hyphen"}
    assert not list(bench.s.uploads.iterdir())  # the chosen file isn't kept


def test_compare_two_in_the_library(bench):
    a = bench.add(story(bench.tmp / "a.epub", tale()))
    b = bench.add(story(bench.tmp / "b.epub", tale(), title="The Lamp Room again"))
    r = bench.ask("post", f"/api/ideas/compare/{a}/with/{b}", json={})["report"]
    assert r["verdict"] == {"better": "equal", "text": "They're equally good. Keep whichever you like."} and r["b"]["title"] == "The Lamp Room again"
    c = bench.add(story(bench.tmp / "c.epub", tale(other=True), title="Another hand"))
    r = bench.ask("post", f"/api/ideas/compare/{a}/with/{c}", json={})["report"]
    assert r["relation"] == "translation" and r["verdict"]["better"] == "unsure" and "different translations" in r["verdict"]["text"]
    assert len(r["pair"]) == 2 and r["pair"][0] in " ".join(x for _, lines in tale() for x in lines)
    d = bench.add(story(bench.tmp / "d.epub", tale(seed=99), title="Something else"))
    words = lambda text: [w for _, lines in text for w in lines]  # noqa: E731
    assert words(tale(seed=99)) != words(tale())
    r = bench.ask("post", f"/api/ideas/compare/{c}/with/{d}", json={})["report"]
    assert r["relation"] == "different" and "two different books" in r["verdict"]["text"]
    bench.web.post(f"/api/ideas/compare/{a}/with/{a}", json={}, expect=400)
    bench.web.post(f"/api/ideas/compare/{a}/with/999", json={}, expect=400)


def test_compare_never_gives_the_story_away(bench):
    text = tale()
    text[7][1][3] += " The butler hid the rnoney himself, and the money was gone."
    text[0][1][0] = "Marit had no money. " + text[0][1][0].replace("carried", "carrled")
    a = bench.add(story(bench.tmp / "a.epub", text))
    clean = [(n, [x.replace("rnoney", "money") for x in lines]) for n, lines in text]
    clean[6][1].append("Money, money and money.")
    r = bench.ask("post", f"/api/ideas/compare/{a}/file", **upload(story(bench.tmp / "b.epub", clean)))["report"]
    late = r["a"]["errors"]["examples"][-1]
    assert (late["word"], late["maybe"], late["text"]) == ("rnoney", "money", "")  # the word alone, without its sentence
    bench.lib.update(a, {"status": "read"})
    r = bench.ask("post", f"/api/ideas/compare/{a}/file", **upload(story(bench.tmp / "b.epub", clean)))["report"]
    assert "butler" in r["a"]["errors"]["examples"][-1]["text"]


def test_compare_odd_books(bench):
    a = bench.add(story(bench.tmp / "a.epub", tale(2)))
    tiny = story(bench.tmp / "tiny.epub", [("One", ["Hello."])])
    r = bench.ask("post", f"/api/ideas/compare/{a}/file", **upload(tiny))["report"]
    assert r["verdict"]["better"] == "a" and "almost no text" in r["verdict"]["text"]
    plain = bench.tmp / "plain.txt"
    plain.write_text("\n\n".join(x for _, lines in tale(2) for x in lines), encoding="utf-8")
    assert bench.ask("post", f"/api/ideas/compare/{a}/file", **upload(plain))["report"]["relation"] == "same"
    japanese = "灯台の部屋は油のにおいがした。鍵は老人が持っていた。夜になると誰も上がらなかった。火曜日の船で女が来た。"
    cjk = bench.add(story(bench.tmp / "j.epub", [("一", [japanese] * 6), ("二", [japanese[::-1]] * 6)], title="灯台", language="ja"))
    assert bench.ask("post", f"/api/ideas/compare/{cjk}/file", **upload(story(bench.tmp / "j2.epub", [("一", [japanese] * 6)], title="灯台",
                                                                              language="ja")))["report"]["verdict"]["better"] == "a"
    (bench.tmp / "broken.epub").write_bytes(b"PK\x03\x04 nonsense")
    job = bench.s.jobs.get(bench.web.post(f"/api/ideas/compare/{a}/file", expect=202, **upload(bench.tmp / "broken.epub"))["job"]["id"])
    bench.done()
    assert job.state == "failed" and "damaged" in job.error


def copy_of(name, chapters, seen=0, language="en"):
    """A Copy straight from chapters, without a file."""
    passages, starts = [], []
    for i, (title, lines) in enumerate(chapters):
        starts.append(booktext.Chapter(title, len(passages)))
        passages += [booktext.Passage(i, n, x, "p" if n else "h1") for n, x in enumerate([title, *lines])]
    return _copies.Copy(name, booktext.BookText(passages, starts), _copies.Meta(language=language), pictures=0, contents=len(chapters), seen=seen)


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


def test_compare_a_text_that_repeats_itself():
    one = manual(1)
    r = _copies.compare(copy_of("A", one), copy_of("B", one[:6] + one[7:]))
    assert r["verdict"]["better"] == "a" and r["findings"][0]["items"][0].startswith("Section 7 (")
    assert _copies.compare(copy_of("A", one), copy_of("B", manual(2)))["relation"] == "different"  # another volume, not an equal copy
    assert _copies.compare(copy_of("A", one), copy_of("B", one))["verdict"]["better"] == "equal"
    dull = [("One", ["All work and no play makes a dull boy."] * 60)]
    r = _copies.compare(copy_of("A", dull), copy_of("B", [("One", ["No play and all work makes a dull boy."] * 60)]))
    assert r["relation"] == "unknown" and "repeats itself" in r["verdict"]["text"]


def test_compare_two_volumes_and_other_languages():
    one, two = prose(1, chapters=12), prose(2, chapters=12)
    r = _copies.compare(copy_of("A", one), copy_of("B", two[:9] + one[:3]))
    assert r["relation"] == "different" and "two volumes" in r["findings"][0]["text"] and r["verdict"]["better"] == "unsure"
    french = "le la de et il elle un une dans que qui ne pas sur pour avec ses son au ce".split()
    assert _copies.compare(copy_of("A", one, language=""), copy_of("B", prose(3, french), language=""))["relation"] == "language"
    assert _copies.compare(copy_of("A", one), copy_of("B", two, language="fr"))["relation"] == "different"  # whatever the file says
    r = _copies.compare(copy_of("A", one), copy_of("B", [(n, x[:-1] if i % 3 else x) for i, (n, x) in enumerate(one)]))
    assert r["verdict"]["better"] == "unsure" and "fewer" in r["findings"][-1]["text"]  # not "the same text"


def test_compare_shows_nothing_of_a_book_not_yet_read():
    one, two = prose(1), prose(2)
    two[7][1][10] += " The rnoney was in the well. money money money money."
    read = copy_of("A", one, seen=10 ** 6)
    read.seen = len(read.text.passages)
    late = _copies.compare(read, copy_of("B", two))["b"]["errors"]["examples"][0]
    assert (late["word"], late["text"]) == ("rnoney", "")
    # The first volume is in the collection as well: what comes after it hasn't been read.
    r = _copies.compare(copy_of("A", one, seen=len(read.text.passages)), copy_of("B", one + two))
    assert r["relation"] == "same" and r["b"]["errors"]["examples"][0]["text"] == ""


def test_compare_with_a_pdf(bench):
    book = bench.add(story(bench.tmp / "a.epub", prose(1)))
    pdf = write_pdf(bench.tmp / "a.pdf", paged([x for n, lines in prose(1) for x in [n, *lines]]))
    r = bench.ask("post", f"/api/ideas/compare/{book}/file", **upload(pdf))["report"]
    assert r["relation"] == "same" and r["verdict"]["better"] == "a" and "Kindle's screen" in r["verdict"]["text"] and not r["b"]["errors"]["count"]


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


def test_scanning_errors_and_ordinary_words():
    say = lambda *lines, title="": _copies.Copy("x", booktext.BookText([booktext.Passage(0, i, t, "p") for i, t in enumerate(lines)]),
                                                _copies.Meta(title=title), seen=99)  # noqa: E731

    def kinds(*lines, extra="", title=""):
        known = _copies.Counter(re.findall(r"[^\W_]+", " ".join((*lines, extra)).casefold()))
        return [(s["kind"], s["word"], s["maybe"]) for s in _copies.slips(say(*lines, title=title), known)]
    assert kinds("He saw the rnoon.", extra="moon moon moon moon") == [("Letters mixed up", "rnoon", "moon")]
    assert kinds("The dis- tance was", extra="distance") == [("A stray hyphen", "dis- tance", "distance")]
    assert kinds("The dis tance was", extra="distance distance") == [("A broken word", "dis tance", "distance")]
    assert kinds("He went.She stayed inthe house ,alone") == [("A missing space", "went.She", "went. She"), ("A missing space", "inthe", "in the")]
    assert kinds("Then 1 was afraid.", "and he walked to the", "142", "door of the house.")[0][2] == "I"
    assert kinds("and he walked to the", "142", "door of the house.") == [("A page header in the text", "142", "")]
    assert kinds("The boat was 142 THE LAMP ROOM late that evening, he thought.", title="The Lamp Room")[0][1] == "142 THE LAMP ROOM"
    fine = "A modern modem, two- and three-storey houses, a part of it, version 1 had it at 10.30. Yes . . . no. The corn, com, barn. Dr. Pell of www.example.com came."
    assert kinds(fine, extra="modern modern modern modern apart apart corn corn corn corn") == []


# -- Swap in a better copy ------------------------------------------------------------------------

def test_swap_keeps_everything_and_can_be_undone(bench):
    text = tale()
    text[3][1][2] = "The old anchor lay under the jetty like a sleeping dog, and nobody dared to wake it."
    old = story(bench.tmp / "old.epub", scanned(text, every=60)[:7])
    book = bench.add(old)
    bench.lib.update(book, {"title": "The Lamp Room", "rating": 4, "tags": ["Sea"]})
    shelf = bench.lib.save_category(None, "Winter", "blue", None)
    bench.lib.shelve(shelf, [book])
    bench.send(book)
    first, inside = bench.file_of(book).read_bytes(), bench.s.text(book).passages
    bench.mark("The Lamp Room", "Ada Quill", inside[5].text)
    bench.mark("The Lamp Room", "Ada Quill", "The old anchor lay under the jetty like a sleeping dog", note="lovely")
    bench.read_to(book, inside[50].text[:30])
    bench.sync()
    bench.lib.set_position(book, 3, .5, 45)
    here = bench.s.text(book).passages[bench.s.here(book)].text
    changed = [(n, [x.replace("like a sleeping dog, and nobody dared to wake it", "as a dog sleeps, and no one dared wake it") for x in lines]) for n,
               lines in text]
    new = story(bench.tmp / "new.epub", [("Title page", ["The Lamp Room, a new edition. " * 3]), *changed], title="Lamp room, the (retail)",
                author="A. Quill")

    r = bench.ask("post", f"/api/ideas/swap/{book}/check", **upload(new))
    assert (r["marks"]["total"], r["marks"]["found"], r["marks"]["close"]) == (2, 1,
                                                                               1) and r["kindle"] and r["old"] == ["EPUB"] and "sync first" in r["again"]
    odd = r["marks"]["odd"][0]
    assert odd["note"] == "lovely" and odd["near"].startswith("The old anchor lay under the jetty as a dog sleeps")
    assert r["report"]["verdict"]["better"] == "b"
    assert bench.lib.db.execute("SELECT count(*) FROM swaps").fetchone()[0] == 0 and bench.s.text(book).passages == inside  # nothing has changed yet

    bench.web.post(f"/api/ideas/swap/{book}/do", json={"token": r["token"]})
    b = bench.web.get(f"/api/books/{book}")
    assert (b["title"], b["authors"], b["rating"], b["tags"], b["categories"], len(b["clippings"])) == ("The Lamp Room", ["Ada Quill"], 4, ["Sea"],
                                                                                                        [shelf], 3)
    assert [f["format"] for f in b["formats"]] == ["epub"] and b["x"]["swap"]["swapped"] and b["kindle"]["percent"]
    assert bench.s.text(book).chapters[0].title == "Title page" and bench.s.text(book).passages[bench.s.here(book)].text == here
    assert bench.lib.position(book)["spine"] == 4  # the same words, one file further on
    assert bench.file_of(book).read_bytes() == first  # the Kindle's copy is as it was
    assert [t["only"] for t in bench.lib.trash_list()] == ["EPUB file"]
    bench.web.post(f"/api/ideas/swap/{book}/do", json={"token": r["token"]}, expect=400)
    bench.read_to(book, 80)
    bench.sync()
    assert 79 < bench.lib.kindle(book)["percent"] < 81  # still read from the old file on the Kindle

    bench.web.post(f"/api/ideas/swap/{book}/undo", json={})
    assert bench.lib.file(book, "epub").read_bytes() == old.read_bytes() and bench.lib.position(book)["spine"] == 3
    assert "swap" not in bench.web.get(f"/api/books/{book}")["x"] and len(bench.lib.trash_list()) == 1
    bench.web.post(f"/api/ideas/swap/{book}/undo", json={}, expect=400)


def test_swap_with_another_book_and_its_dangers(bench):
    book = bench.add(story(bench.tmp / "a.epub", tale()))
    bench.done(bench.s.convert_books([book], "azw3"))
    other = bench.add(story(bench.tmp / "b.epub",
                            [*tale(), ("Afterword", ["Some last words about the sea and the people who live by it, by the author herself. " * 3])],
                            title="Lamp Room, complete"))
    r = bench.ask("post", f"/api/ideas/swap/{book}/check", json={"other": other})
    assert r["marks"] == {"total": 0, "found": 0, "close": 0, "odd": []} and r["other"] == other and not r["kindle"] and r["old"] == ["EPUB", "AZW3"]
    bench.lib.set_cover(book, png("green"))  # editing the details is no obstacle, a changed file is
    bench.web.post(f"/api/ideas/swap/{book}/do", json={"token": r["token"], "trash_other": True})
    assert [f["format"] for f in bench.lib.book(book)["formats"]] == ["epub"] and bench.lib.search()["total"] == 1
    assert bench.s.text(book).chapters[-1].title == "Afterword"
    bench.web.post(f"/api/ideas/swap/{book}/undo", json={})
    assert [f["format"] for f in bench.lib.book(book)["formats"]] == ["epub", "azw3"] and bench.lib.search()["total"] == 2
    same = bench.s.jobs.get(bench.web.post(f"/api/ideas/swap/{book}/check", expect=202, **upload(bench.tmp / "a.epub"))["job"]["id"])
    bench.done()
    assert same.state == "failed" and "same file" in same.error
    r = bench.ask("post", f"/api/ideas/swap/{book}/check", **upload(story(bench.tmp / "c.epub", tale(3))))
    bench.lib.remove_format(book, "azw3")
    bench.web.post(f"/api/ideas/swap/{book}/do", json={"token": r["token"]}, expect=400)
    bench.lib.delete([book])
    bench.web.post(f"/api/ideas/swap/{book}/do", json={"token": r["token"]}, expect=400)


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


def state(bench, book):
    """Everything a change must leave alone when it fails, and undoing must bring back."""
    lib = bench.lib
    return (sorted((f["format"], f["made"], lib.file(book, f["format"]).read_bytes()) for f in lib.book(book)["formats"]), lib.position(book),
            len(lib.trash_list()), lib.db.execute("SELECT count(*) FROM swaps").fetchone()[0],
            lib.db.execute("SELECT count(*) FROM typo_batches").fetchone()[0])


def test_a_swap_or_undo_that_fails_at_the_end(bench, monkeypatch):
    book = bench.add(story(bench.tmp / "a.epub", tale()))
    bench.done(bench.s.convert_books([book], "azw3"))
    bench.lib.set_position(book, 3, .5, 45)
    before = state(bench, book)

    def full(*_):
        raise sqlite3.OperationalError("database or disk is full")
    r = bench.ask("post", f"/api/ideas/swap/{book}/check", **upload(story(bench.tmp / "b.epub", tale(7))))
    with monkeypatch.context() as m:
        m.setattr("quire.ideas.swap.now", full)
        said = bench.web.post(f"/api/ideas/swap/{book}/do", json={"token": r["token"]}, expect=400)["error"]
    assert "Nothing was lost" in said and state(bench, book) == before
    bench.web.post(f"/api/ideas/swap/{book}/do", json={"token": r["token"]})
    after = state(bench, book)
    assert after != before
    with bench.lib.tx() as db:
        db.execute("CREATE TRIGGER stop BEFORE DELETE ON swaps BEGIN SELECT RAISE(ABORT, 'the disk is full'); END")
    bench.web.post(f"/api/ideas/swap/{book}/undo", json={}, expect=400)
    assert state(bench, book) == after
    with bench.lib.tx() as db:
        db.execute("DROP TRIGGER stop")
    bench.web.post(f"/api/ideas/swap/{book}/undo", json={})
    assert state(bench, book)[:2] == before[:2]


def test_undo_a_swap_much_later(bench):
    text = tale()
    book = bench.add(story(bench.tmp / "a.epub", text))
    bench.lib.set_position(book, 3, .5, 45)
    r = bench.ask("post", f"/api/ideas/swap/{book}/check", **upload(story(bench.tmp / "b.epub", [("Title page", ["The Lamp Room. " * 9]), *text])))
    bench.web.post(f"/api/ideas/swap/{book}/do", json={"token": r["token"]})
    bench.done(bench.s.convert_books([book], "azw3"))  # made from the new copy, so it goes with it
    bench.lib.set_position(book, 7, 0, 76)  # read on in the new copy
    words = bench.s.text(book).passages[bench.s.text(book).at(76)].text
    bench.done()
    from quire.library import Library
    from quire.ideas.swap import Swap
    bench.lib.close()
    again = Library(bench.lib.root)  # as after a restart
    bench.s.lib = bench.s.ideas.all["swap"].lib = bench.lib = again
    Swap.undo(bench.s.ideas.all["swap"], book)
    bench.done()
    assert [f["format"] for f in again.book(book)["formats"]] == ["epub"] and again.file(book, "epub").read_bytes() == (bench.tmp / "a.epub").read_bytes()
    place, old = again.position(book), bench.s.text(book)
    assert place["percent"] == 76 and place["spine"] == old.passages[old.find(words, 76).start].part


def test_two_swaps_keep_the_kindles_own_copy(bench):
    from quire import convert
    from quire.meta import Meta
    paths = []
    for n in range(3):
        story(bench.tmp / f"{n}.epub", tale(3 + n))
        paths.append(bench.tmp / f"{n}.azw3")
        convert.convert(bench.tmp / f"{n}.epub", "epub", paths[-1], "azw3", Meta(title="The Lamp Room", authors=["Ada Quill"]))
    book = bench.add(paths[0])
    for path in paths[1:]:
        r = bench.ask("post", f"/api/ideas/swap/{book}/check", **upload(path))
        bench.web.post(f"/api/ideas/swap/{book}/do", json={"token": r["token"]})
    kept = [p.read_bytes() for p in bench.s.kept.iterdir()]
    assert paths[0].read_bytes() in kept  # the one on the Kindle, which the place there is read from


def test_swap_says_when_the_other_book_stays(bench, monkeypatch):
    book, other = bench.add(story(bench.tmp / "a.epub", tale(3))), bench.add(story(bench.tmp / "b.epub", tale(4), title="Lamp Room"))
    r = bench.ask("post", f"/api/ideas/swap/{book}/check", json={"other": other})
    monkeypatch.setattr(bench.lib, "delete", lambda ids: {"tokens": [], "errors": ["It's open in another program."]})
    assert bench.web.post(f"/api/ideas/swap/{book}/do", json={"token": r["token"], "trash_other": True})["problems"] == ["It's open in another program."]


# -- Fix a typo from the Kindle --------------------------------------------------------------------

SLIPS = [("One", ["They left there coats in the hall.", "There was a lamp. There, by the door, it burned.",
                  "<p>He put it over th<i>er</i>e and <b>slept</b>, for teh night was long.</p>"]),
         ("Two", ["<p epub:type=\"bridgehead\">Teh boat was late.</p>".replace("epub:type=\"bridgehead\"", 'class="x"'),
                  "She waited, and teh gulls waited too.", "Could of been worse, he said."])]


def test_typo_from_highlight_to_book(bench):
    path = story(bench.tmp / "a.epub", SLIPS)
    book = bench.add(path)
    bench.send(book)
    raw = bench.shown(bench.file_of(book))
    bench.at = raw.index("there coats") // 150 - 9  # mark() adds ten, and locations count from one
    bench.mark("The Lamp Room", "Ada Quill", "there", note="fix their")
    bench.at = raw.index("teh night") // 150 - 9
    bench.mark("The Lamp Room", "Ada Quill", "teh", note="Fix: the")
    bench.mark("The Lamp Room", "Ada Quill", "She waited", note="fixed on the sea")
    said = bench.sync()["said"]
    assert said == ["You marked 2 typos to fix. Look under Typos to correct the book."] and bench.web.get("/api/ideas/typo/count") == {"n": 2}
    assert [b["id"] for b in bench.web.get("/api/ideas/typo")["books"]] == [book]
    look = bench.web.get(f"/api/ideas/typo/{book}")
    there, teh = look["fixes"]
    assert (there["old"], there["new"]) == ("there", "their") and there["common"] and there["places"][0]["before"] == "They left "
    assert [p["tick"] for p in there["places"]] == [True, False] and there["places"][1]["words"] == "there"  # "There" isn't the same words
    assert (teh["old"], teh["new"], len(teh["places"])) == ("teh", "the", 2) and all(p["tick"] for p in teh["places"])
    assert any(p["later"] for p in teh["places"]) and look["kindle"] and "sync first" in look["again"]
    before = bench.lib.file(book, "epub").read_bytes()
    assert before == path.read_bytes()

    fixes = [{"mark": f["mark"], "old": f["old"], "new": f["new"], "places": [p["id"] for p in f["places"] if p["tick"]]} for f in look["fixes"]]
    done = bench.web.post(f"/api/ideas/typo/{book}/fix", json={"stamp": look["stamp"], "fixes": fixes})
    assert done["count"] == 3
    with Epub(bench.lib.file(book, "epub")) as fixed, Epub(path) as was:
        one, two = (fixed.read(f"OEBPS/ch{i}.xhtml").decode() for i in (0, 1))
        assert "They left their coats" in one and "over th<i>er</i>e and <b>slept</b>, for the night" in one and "and the gulls" in two
        assert "Teh boat" in two and 'id="t0"' in one and '<html xmlns="http://www.w3.org/1999/xhtml"' in one
        assert fixed.read("OEBPS/content.opf") == was.read("OEBPS/content.opf")
    assert bench.web.get("/api/ideas/typo/count") == {"n": 0}
    page = bench.web.get("/api/ideas/typo")
    assert not page["books"] and page["done"][0]["undo"] and page["done"][0]["fixes"][0] == {"old": "there", "new": "their", "places": 1}
    bench.web.post(f"/api/ideas/typo/{book}/fix", json={"stamp": look["stamp"], "fixes": fixes}, expect=400)
    bench.sync()
    assert bench.web.get("/api/ideas/typo/count") == {"n": 0}
    bench.web.post(f"/api/ideas/typo/{book}/undo/{done['batch']}", json={})
    assert bench.lib.file(book, "epub").read_bytes() == before and bench.web.get("/api/ideas/typo/count") == {"n": 2}
    bench.web.post(f"/api/ideas/typo/skip/{there['mark']}", json={})
    assert bench.web.get("/api/ideas/typo/count") == {"n": 1}
    bench.web.post(f"/api/ideas/typo/skip/{there['mark']}", json={"undo": True})
    assert bench.web.get("/api/ideas/typo/count") == {"n": 2}


def test_typo_without_the_kindles_copy_finds_the_right_place(bench):
    text = prose(5, chapters=10)
    text[0][1][2] += " And teh boat left."
    text[9][1][12] += " So teh money was in the well."
    book = bench.add(story(bench.tmp / "a.epub", text))
    bench.at = 5  # near the front, and the only highlight there is
    bench.mark("The Lamp Room", "Ada Quill", "teh", note="fix the")
    bench.sync()
    f = bench.web.get(f"/api/ideas/typo/{book}")["fixes"][0]
    assert "boat" in f["places"][0]["after"] and f["places"][0]["marked"] and [p["later"] for p in f["places"]] == [False, True]


def test_typo_looks_the_place_up_in_the_copy_on_the_kindle(bench):
    text = prose(5, chapters=10)
    for c in range(0, 10, 2):
        text[c][1][6] += f" Then teh boat came in {c}."
    book = bench.add(story(bench.tmp / "a.epub", text))
    bench.send(book)
    there = bench.file_of(book)
    raw = bench.shown(there)
    longer = story(bench.tmp / "b.epub", [("Before", [" ".join(["A long foreword."] * 60)] * 25), *text])
    from quire import convert
    from quire.meta import Meta
    convert.convert(longer, "epub", bench.tmp / "b.azw3", "azw3", Meta(title="x"))
    for n, (name, data) in enumerate((("right", there.read_bytes()), ("wrong", (bench.tmp / "b.azw3").read_bytes()))):
        path = bench.s.kept / f"{book}-{name}-1-1.azw3"
        path.write_bytes(data)
        os.utime(path, (1.7e9 + n, 1.7e9 + n))  # the newest isn't always the one that is there
    bench.at = raw.encode().index(b"teh boat came in 4") // 150 - 9
    bench.mark("The Lamp Room", "Ada Quill", "teh", note="fix the")
    said = " ".join(text[6][1][3].split()[:20])
    bench.at = raw.encode().index(said.encode()) // 150 - 9
    bench.mark("The Lamp Room", "Ada Quill", said)
    bench.sync()
    f = bench.web.get(f"/api/ideas/typo/{book}")["fixes"][0]
    assert "came in 4" in f["places"][0]["after"] and f["sure"]
    idea = bench.s.ideas.all["typo"]
    assert b"A long foreword" in idea._on_kindle(book, [])[0]  # with nothing to go by, the newest


def test_typo_leaves_the_rest_of_the_file_alone(tmp_path):
    path = story(tmp_path / "a.epub", SLIPS)
    with zipfile.ZipFile(path) as z:
        files = {n: z.read(n) for n in z.namelist()}
    files["OEBPS/content.opf"] = files["OEBPS/content.opf"].replace(b'"ch1.xhtml"', "\"caf\u00e9.xhtml\"".encode())
    files["OEBPS/caf#.xhtml"] = files.pop("OEBPS/ch1.xhtml").replace(b"<title>c</title>", b'<title></title><script src="x.js"></script>')
    # As an old zip tool writes it: the name in UTF-8, without a word about that.
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name.replace("caf#.xhtml", "cafXX.xhtml"), data)
    path.write_bytes(path.read_bytes().replace(b"cafXX.xhtml", b"caf\xc3\xa9.xhtml"))
    assert len(booktext.read(path, "epub").parts) == 2
    with Epub(path) as book:
        raw = typo.stretches(parse_html(book.read(book.spine[1].href)))[1][0]
    assert typo.rewrite(path, tmp_path / "b.epub", {1: [(1, 0, 3, "The")]}, {(1, 1, 0): raw[:3]}) == 1
    after = booktext.read(tmp_path / "b.epub", "epub")
    assert len(after.parts) == 2 and any(p.text == "The boat was late." for p in after.passages)
    with zipfile.ZipFile(tmp_path / "b.epub") as z:
        assert "OEBPS/caf\u00e9.xhtml" in z.namelist()
        page = z.read("OEBPS/caf\u00e9.xhtml")
    assert b"<title></title>" in page and b'<script src="x.js"></script>' in page  # <title/> hides a page from careless readers


def test_typo_in_a_kindle_book_adds_an_epub(bench):
    from quire import convert
    from quire.meta import Meta
    path = story(bench.tmp / "a.epub", SLIPS)
    convert.convert(path, "epub", bench.tmp / "a.azw3", "azw3", Meta(title="The Lamp Room", authors=["Ada Quill"]))
    book = bench.add(bench.tmp / "a.azw3")
    bench.mark("The Lamp Room", "Ada Quill", "Could of", note="fix could have")
    bench.sync()
    look = bench.web.get(f"/api/ideas/typo/{book}")
    f = look["fixes"][0]
    assert "is in AZW3" in look["about"] and (f["old"], f["new"], f["sure"]) == ("Could of", "Could have", True)
    r = bench.web.post(f"/api/ideas/typo/{book}/fix", json={"stamp": look["stamp"], "fixes": [{"mark": f["mark"], "old": f["old"], "new": f["new"],
                                                                                               "places": [f["places"][0]["id"]]}]})
    assert [x["format"] for x in bench.lib.book(book)["formats"]] == ["epub", "azw3"] and "Could have been worse" in " ".join(p.text
                                                                                                                              for p in bench.s.text(book).passages)
    bench.send(book)
    assert "Could have been worse" in bench.shown(bench.file_of(book))
    bench.web.post(f"/api/ideas/typo/{book}/undo/{r['batch']}", json={})
    assert [x["format"] for x in bench.lib.book(book)["formats"]] == ["azw3"]


@pytest.mark.parametrize("marked,note,want", [
    ("there", "their", ("there", "their")), ("there,", "their", ("there", "their")), ("There", "their", ("There", "Their")),
    ("THERE", "their", ("THERE", "THEIR")),
    ("They left there coats", "their", ("there", "their")), ("the boat sank slowly", "elephant", None), ("mrs pell", "Mrs Pell",
                                                                                                         ("mrs pell", "Mrs Pell")),
    ("their", "their", None), ("Could of", "could have", ("Could of", "Could have")), ("\u201cTeh", "the", ("Teh", "The")),
    ("end", "end.", ("end", "end."))])
def test_what_a_note_means(marked, note, want):
    assert typo.meant(marked, note) == want


def test_words_over_markup():
    page = b"<html xmlns='http://www.w3.org/1999/xhtml'><body><div>Loose text <p>It was a <i>very</i> <b>da</b>rk<br/>nite, he sa<!-- x -->id.</p> tail <ul><li>one</li></ul> end</div></body></html>"
    root = parse_html(page)
    assert [" ".join(r.split()) for r, _ in typo.stretches(root)] == [t for _, t, _ in booktext.blocks(root)]
    raw, nodes = typo.stretches(root)[1]
    m = typo.pattern("very dark nite").search(raw)
    typo.replace(raw, nodes, m.start(), m.end(), "very bright night")
    from lxml import etree
    out = etree.tostring(root).decode()
    assert "<i>very</i> <b>bright</b>" in out and "<br/>night, he said." in out
    for new, want in (("dark", "It was a <i></i><b>da</b>rk"), ("a very very dark", "<i>very</i> very <b>da</b>rk")):
        root = parse_html(page)
        raw, nodes = typo.stretches(root)[1]
        m = typo.pattern("very dark" if new == "dark" else "a very dark").search(raw)
        typo.replace(raw, nodes, m.start(), m.end(), new)
        assert want in etree.tostring(root).decode()
    assert not typo.pattern("the").search("then other the-re the're") and typo.pattern("don't").search("I don\u2019t know")


def test_typo_odd_cases(bench):
    book = bench.add(story(bench.tmp / "a.epub", SLIPS))
    bench.mark("The Lamp Room", "Ada Quill", "not in this book", note="fix nothing")
    bench.mark("The Lamp Room", "Ada Quill", "She waited, and teh gulls waited too", note="fix sea birds")
    bench.mark("Some other book", "Nobody", "teh", note="fix the")
    bench.sync()
    a, b = bench.web.get(f"/api/ideas/typo/{book}")["fixes"]
    assert not a["places"] and "can't find" in a["why"] and "can't tell" in b["why"] and b["new"] == b["old"]
    bench.web.post(f"/api/ideas/typo/{book}/fix", json={"stamp": "old", "fixes": [{"mark": b["mark"], "old": "x", "new": "y",
                                                                                   "places": [[0, 0, 0, 1]]}]}, expect=400)
    bench.web.post(f"/api/ideas/typo/{book}/fix", json={"fixes": []}, expect=400)
    bench.lib.delete([book])
    assert bench.web.get("/api/ideas/typo") == {"books": [], "done": []}
    bench.web.get(f"/api/ideas/typo/{book}", expect=400)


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
    _reflow.write(pdf, tmp_path / "head.pdf", {}, _copies.Meta(title="x"), tmp_path / "head.epub")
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
