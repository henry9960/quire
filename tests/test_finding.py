"""Finding and choosing: searching inside books, the reading list, one answer for a title, and picking a translator."""
import csv
import gzip
import io
import json
import re
import shutil
import time
from http.client import IncompleteRead

import pytest
from bench import Bench, story

from quire import online
from quire.ideas import passages, reach, reclist, translator
from quire.sources import BookSource, Found
from quire.util import QuireError

PAD = "The tide went out past the third post and the men sat mending what the week had torn, and nobody hurried them about it at all. "
LIGHT = [("One", ["The lamp room smelled of oil. Mr Ferris kept the key.", "Nobody went up after dark.", PAD * 3]),
         ("Two", ["Anna Pell had never been so lonely as in the keeper's kitchen, with the wind talking and nobody to answer it.", PAD * 4]),
         ("Three", [PAD * 4, "She was lonely again the night the keeper died, and this time she knew why.", PAD * 2])]
KEYS = ("passages", "reclist", "reach", "translator")


@pytest.fixture
def bench(tmp_path):
    b = Bench(tmp_path, on=KEYS)
    b.s.finder._built_in = []
    b.lib.set_setting("lookup", False)
    yield b
    b.close()


def words(book):
    return ["".join(t for t, _ in p["parts"]) for p in book["hits"]]


def hits(book):
    return [t for p in book["hits"] for t, hit in p["parts"] if hit]


# -- searching inside books ------------------------------------------------------------------------

def test_a_thought_finds_its_passages(bench):
    lamp = bench.add(story(bench.tmp / "a.epub", LIGHT))
    salt = bench.add(story(bench.tmp / "b.epub", [("Alone", ["Being lonely is a kind of weather, said the keeper.", PAD * 4])], "The Salt Road", "Ina Marsh"))
    web = bench.client()
    got = web.get("/api/ideas/passages/search?q=what is it like to be a lonely keeper?")
    assert got["reading"] is None and {b["id"] for b in got["books"]} == {lamp, salt}
    first = next(b for b in got["books"] if b["id"] == lamp)
    assert any("keeper's kitchen" in w for w in words(first)) and {h.casefold() for h in hits(first)} <= {"lonely", "keeper"}
    assert first["hits"][0]["chapter"] in ("Two", "Three") and first["state"] == "unread" and 0 < first["hits"][0]["percent"] < 100
    assert not web.get("/api/ideas/passages/search?q=helicopter")["books"]
    found = web.get("/api/ideas/passages/search?q=mended")["books"][0]  # another ending of the same word
    assert "mending" in hits(found) and len(found["hits"]) <= 3


def test_phrases_and_odd_input(bench):
    bench.add(story(bench.tmp / "a.epub", LIGHT))
    web = bench.client()
    ask = lambda q, **more: web.call("GET", "/api/ideas/passages/search", query_string={"q": q}, **more)  # noqa: E731
    assert "lamp room" in hits(ask('"lamp room"')["books"][0]) and not ask('"room lamp"')["books"]
    assert ask("\u201clamp room\u201d Ferris")["books"]
    for odd in ('lamp" OR 1', "lamp AND", "NEAR(lamp oil)", "text:lamp*", "(lamp", "lamp^2 -oil", "lamp\0", "don't lamp", "grams : lamp", "a" * 3000, '"', "the and of", "'lamp'; DROP TABLE books"):
        try:
            passages.understood(odd)
            r = web.call("GET", "/api/ideas/passages/search", query_string={"q": odd}, expect=400 if odd == '"' else 200)
            assert odd == '"' or "books" in r
        except AssertionError as e:
            raise AssertionError(odd) from e
    for none in ("", "  ", "?!"):
        assert "few words" in ask(none, expect=400)["error"]


def test_nothing_from_later_pages(bench):
    book = bench.add(story(bench.tmp / "a.epub", LIGHT))
    bench.send(book)
    bench.read_to(book, "Anna Pell had never")
    bench.sync()
    web = bench.client()
    b = web.get("/api/ideas/passages/search?q=lonely keeper")["books"][0]
    assert b["later"] >= 1 and b["state"] == "reading" and not any("died" in w for w in words(b)) and "died" not in json.dumps(b)
    b = web.get(f"/api/ideas/passages/search?q=lonely keeper&book={book}&later=1")["books"][0]
    assert any("keeper died" in w for w in words(b))
    bench.lib.update(book, {"status": "read"})
    assert web.get("/api/ideas/passages/search?q=lonely keeper")["books"][0]["later"] == 0


def test_a_book_being_read_with_no_place(bench):
    book = bench.add(story(bench.tmp / "a.epub", LIGHT))
    bench.lib.update(book, {"status": "reading"})
    b = bench.client().get("/api/ideas/passages/search?q=lonely")["books"][0]
    assert b["state"] == "unknown" and not b["hits"] and b["later"]


def test_three_from_each_book_and_more(bench):
    many = [(f"Chapter {n}", [f"The orchard gate stood open on day {n}. " + PAD * 4]) for n in range(9)]
    book = bench.add(story(bench.tmp / "a.epub", many))
    web = bench.client()
    b = web.get("/api/ideas/passages/search?q=orchard gate")["books"][0]
    assert len(b["hits"]) == 3 and b["more"] == 6
    assert len(web.get(f"/api/ideas/passages/search?q=orchard gate&book={book}")["books"][0]["hits"]) == 9


def test_close_words_come_first(bench):
    far = "The orchard was bare. " + PAD * 2 + "Somebody shut a gate."
    bench.add(story(bench.tmp / "a.epub", [("One", [far, PAD * 4]), ("Two", [PAD * 2 + "He leaned on the orchard gate."]), ("Three", ["A gate. " + PAD * 3])]))
    b = bench.client().get("/api/ideas/passages/search?q=orchard gate")["books"][0]
    assert "leaned on the orchard gate" in words(b)[0] and "orchard was bare" in words(b)[1] and len(b["hits"]) == 2


def test_chinese_japanese_and_korean(bench):
    bench.add(story(bench.tmp / "a.epub", [("一", ["祖母は毎朝、静かな台所で豆を煮ていた。", "雨の日の灯台には誰も来なかった。大雨"])], "灯台", "山田", language="ja"))
    bench.add(story(bench.tmp / "b.epub", [("一", ["他喜欢安静的早晨。那天早上没有人说话。"])], "早晨", "李明", language="zh"))
    bench.add(story(bench.tmp / "c.epub", [("하나", ["그는 도서관에서 오래된 지도를 찾았다."])], "지도", "김철", language="ko"))
    web = bench.client()
    ask = lambda q: web.call("GET", "/api/ideas/passages/search", query_string={"q": q})["books"]  # noqa: E731
    assert [b["title"] for b in ask("灯台")] == ["灯台"] and "灯台" in hits(ask("灯台")[0])
    assert ask("静かな台所")[0]["title"] == "灯台" and ask("安静的早晨")[0]["title"] == "早晨"
    assert ask("雨")[0]["title"] == "灯台" and ask("도서관")[0]["title"] == "지도"
    assert ask("“毎朝、静かな台所”") and not ask("“台所静か”") and not ask("飛行機")


def test_the_index_follows_the_library(bench):
    book = bench.add(story(bench.tmp / "a.epub", LIGHT))
    rows = lambda: bench.lib.db.execute("SELECT count(*) FROM passages_text").fetchone()[0]  # noqa: E731
    before = rows()
    assert before
    bench.s.ideas.all["passages"].study(book, bench.s.text(book))
    assert rows() == before
    bench.lib.delete([book])
    assert rows() == 0
    bench.s.ideas.all["passages"].study(book, bench.s.text(bench.add(story(bench.tmp / "b.epub", LIGHT, "Another"))))
    assert not bench.lib.db.execute("SELECT 1 FROM passages_text WHERE rowid BETWEEN ? AND ?", (book * passages.STRIDE, (book + 1) * passages.STRIDE - 1)).fetchone()


def test_it_says_how_far_the_reading_is(bench):
    bench.s.ideas.turn("passages", False)
    for n in range(3):
        bench.add(story(bench.tmp / f"{n}.epub", LIGHT, f"Book {n}"))
    idea = bench.s.ideas.all["passages"]
    bench.lib.db.execute("DELETE FROM studied WHERE idea='passages'")
    bench.lib.db.execute("INSERT INTO studied SELECT 'passages', min(id), 'x' FROM books")
    from quire.ideas._finding import reading
    assert reading(idea) == {"done": 1, "total": 3}
    bench.done()
    bench.s.ideas.turn("passages", True)
    bench.done()
    assert reading(idea) is None


def test_awkward_books_can_be_searched(bench):
    from quire.booktext import BookText, Passage
    idea = bench.s.ideas.all["passages"]
    book = bench.add(story(bench.tmp / "a.epub", LIGHT))
    idea.study(book, BookText([]))
    idea.study(book, BookText([Passage(0, 0, "word " * 20000, "p"), Passage(0, 1, "\u2003...", "p"), Passage(0, 2, "x" * 9000, "p")]))
    got = bench.client().get("/api/ideas/passages/search?q=word")["books"][0]
    assert all(len(w) < 3000 for w in words(got))
    long = BookText([Passage(0, n, f"Line {n} of the long log says the sea was calm.", "p") for n in range(60000)])
    began = time.monotonic()
    idea.study(book, long)
    assert bench.client().get("/api/ideas/passages/search?q=calm sea")["books"] and time.monotonic() - began < 30


def test_gutenbergs_notices_are_left_out(bench):
    bench.add(story(bench.tmp / "a.epub", [("Notice", ["Freedom to copy this.", "*** START OF THE PROJECT GUTENBERG EBOOK THE LAMP ROOM ***"]), ("One", ["She walked to the harbour. " + PAD]),
                                           ("End", ["*** END OF THE PROJECT GUTENBERG EBOOK THE LAMP ROOM ***", "Freedom to donate."])]))
    web = bench.client()
    assert web.get("/api/ideas/passages/search?q=harbour")["books"] and not web.get("/api/ideas/passages/search?q=freedom")["books"]


def test_passages_go_to_the_kindle_and_come_back(bench):
    lamp = bench.add(story(bench.tmp / "a.epub", LIGHT))
    bench.add(story(bench.tmp / "b.epub", [("Alone", ["Being lonely is a kind of weather, said the keeper & <b>.", PAD * 4])], "The Salt Road", "Ina Marsh"))
    web = bench.client()
    found = web.get("/api/ideas/passages/search?q=lonely keeper")["books"]
    ids = [b["hits"][0]["id"] for b in found]
    assert "job" in web.post("/api/ideas/passages/send", json={"q": "lonely keeper", "ids": ids}, expect=202)
    bench.done()
    (name, path), = bench.files().items()
    shown = bench.shown(path)
    assert name == "My books on lonely keeper - Quire.azw3" and "The Salt Road" in shown and ">Alone</p>" not in shown and "said the keeper &amp; &lt;b&gt;." in shown and "% in" in shown
    bench.mark("My books on lonely keeper", "Quire", "with the wind talking and nobody to answer it", note="same as mine")
    said = bench.sync()["said"]
    assert len(said) == 1 and {(c["kind"], c["text"]) for c in bench.lib.clippings(lamp)} == {("highlight", "with the wind talking and nobody to answer it"), ("note", "same as mine")}
    web.post("/api/ideas/passages/send", json={"q": "x", "ids": []}, expect=400)
    web.post("/api/ideas/passages/send", json={"q": "x", "ids": [5]}, expect=400)
    shutil.rmtree(bench.kindle)
    bench.s.devices.rescan()
    assert web.post("/api/ideas/passages/send", json={"q": "wind " * 60, "ids": ids})["title"].startswith("My books on wind")


def test_answers_are_filed_only_where_they_are_certain(bench):
    """Words that stand in two of the books, a note that comes in after its highlight, and words that are in neither."""
    lamp = bench.add(story(bench.tmp / "a.epub", [("One", ["The orchard was bare that year. " + PAD * 3, "Later the gate stood open all night."])]))
    salt = bench.add(story(bench.tmp / "b.epub", [("One", ["The orchard, they say. The gate stood open all night. " + PAD])], "The Salt Road", "Ina Marsh"))
    web = bench.client()
    ids = [h["id"] for b in web.get("/api/ideas/passages/search?q=orchard")["books"] for h in b["hits"]]
    web.post("/api/ideas/passages/send", json={"q": "orchard", "ids": ids}, expect=202)
    bench.done()
    title = "My books on orchard"
    bench.mark(title, "Quire", "The orchard, they say")
    at = bench.at
    bench.mark(title, "Quire", "gate stood open all night")
    bench.mark(title, "Quire", "Passages from 2 books of yours")
    assert "couldn't be matched to one book" in bench.sync()["said"][1]
    with open(bench.kindle / "documents" / "My Clippings.txt", "ab") as f:
        f.write(f"{title} (Quire)\r\n- Your Note on Location {at + 2} | Added on Sunday, 27 December 2026 10:00:10\r\n\r\nlate\r\n==========\r\n".encode())
    bench.sync()
    assert [(c["kind"], c["text"]) for c in bench.lib.clippings(salt)] == [("highlight", "The orchard, they say"), ("note", "late")]
    assert not bench.lib.clippings(lamp)
    assert {c["text"] for c in bench.lib.clippings() if c["title"] == title} == {"gate stood open all night", "Passages from 2 books of yours"}


def test_an_assistant_may_not_read_passages(bench):
    from quire.server import create_app
    bench.add(story(bench.tmp / "a.epub", LIGHT))
    c, head = create_app(bench.s, "secret", agent_token="helper").test_client(), {"X-Quire-Agent": "helper"}
    r = c.get("/api/ideas/passages/search?q=lonely", headers=head, base_url="http://127.0.0.1")
    assert r.status_code == 403 and b"lonely" not in r.data
    assert c.post("/api/ideas/passages/send", json={"q": "x", "ids": [1]}, headers=head, base_url="http://127.0.0.1").status_code == 403


# -- the reading list ----------------------------------------------------------------------------------

I = lambda t: f"{reclist.OPEN}{t}{reclist.SHUT}"  # noqa: E731, E741


@pytest.mark.parametrize("text, want", [
    (f"If you read one book on tides, read {I('The Salt Road')} by Ina Marsh.", [("The Salt Road", "Ina Marsh")]),
    (f"I still think of Tom Bell\u2019s memoir {I('Nine Winters')}, which she lent me.", [("Nine Winters", "Tom Bell")]),
    (f"She recommended {I('The Glass Orchard')} to everyone.", [("The Glass Orchard", "")]),
    (f"The best novel about it is {I('Low Water,')} by J. R. Hale.", [("Low Water", "J. R. Hale")]),
    ("There is a good book called \u201cThe Salt Road\u201d by Ina Marsh.", [("The Salt Road", "Ina Marsh")]),
    (f"We saw {I('The Salt Road')} by Ina Marsh, a film nobody liked.", []),
    (f"He was reading {I('The Times')} by the window.", []),
    (f"I read {I('every')} word of it.", []),
    (f"She sailed on Nelson\u2019s {I('Victory')} and wrote home.", []),
    ("\u201cStay Here,\u201d by Tuesday he had read the book.", []),
    (f"Mr. Hale read it twice. {I('Low Water')} by J. R. Hale is a painting.", []),
    (f"{I('No')}, said Tom Bell.", []),
    (f"Bell\u2019s {I('Harbour Variations')} played while I read.", []),
    (f"Bell\u2019s {I('The Shining Path')} is better than the book.", []),
    (f"Marsh\u2019s {I('The Salt Road')} is still the best book on tides.", [("The Salt Road", "Marsh")]),
])
def test_what_counts_as_a_mention(text, want):
    assert [(t, a) for t, a, _ in reclist.mentions(text)] == want


def test_only_books_are_read():
    assert not reclist.mentions(f"She was reading Tom\u2019s {I('Diary')} when he came in.") and not reclist.mentions(f"He was reading {I('Le Monde')} in bed.")
    assert reclist.mentions(f"I was reading Ina Marsh\u2019s {I('Tides')} again.")


def test_one_enormous_paragraph_with_mentions():
    text = "The tide went out and Mr. Hale mended the net again today. " * 2000 + "I like \u201cThe Salt Road\u201d by Ina Marsh, a good book. " * 200
    began = time.monotonic()
    found = reclist.mentions(text)
    assert len(found) == 200 and found[9][2] == "I like \u201cThe Salt Road\u201d by Ina Marsh, a good book." and time.monotonic() - began < 10


def test_an_opening_without_full_stops():
    from quire.booktext import BookText, Passage
    from quire.ideas._openings import opening
    ((_, text),) = opening(BookText([Passage(0, 0, "word " * 50000, "p")]), "T", [])
    assert len(text.split()) <= 1200


def test_bibliography_lines():
    assert reclist.listed(f"Marsh, Ina. {I('The Salt Road')}. Harbour Press, 1998.")[:2] == ("The Salt Road", "Ina Marsh")
    assert reclist.listed(f"Tom Bell, {I('Nine winters on the ice')} (Quay Books, 2004)")[:2] == ("Nine winters on the ice", "Tom Bell")
    assert reclist.listed(f"Hale, J. \u201cOn Tides.\u201d {I('Sea Studies')} 12 (1999): 4\u20139.") is None
    assert reclist.listed("Introduction") is None and reclist.listed(I("The Salt Road")) is None


ESSAYS = [("Tides", ["<p>Nobody explains it better than Ina Marsh. Her book <i>The Salt </i><em>Road: A Life of Tides</em> by Ina Marsh is the one I give people. It rains.</p>", PAD * 5]),
          ("Ice", [PAD * 3, "<p>My uncle read <span style='font-style: italic'>Nine Winters</span> by Tom Bell every year.</p>", PAD * 2]),
          ("Further Reading", ["<p>Hale, J. R. <i>Low Water</i>. Quay Books, 2004.</p>", "<p>Marsh, Ina. <i>The Salt Road</i>. Harbour Press, 1998.</p>", "<p>Quill, Ada. <i>The Lamp Room</i>. 2001.</p>"])]


def test_the_reading_list(bench):
    book = bench.add(story(bench.tmp / "a.epub", ESSAYS, "Notes from the Shore", "Ada Quill"))
    web = bench.client()
    got = web.get("/api/ideas/reclist/list")
    assert not got["entries"] and got["unread"] == [{"id": book, "title": "Notes from the Shore", "whole": False, "more": 4}]  # not started yet
    got = web.put("/api/ideas/reclist/whole", json={"ids": [book]})
    assert [(e["title"], e["author"], e["listed"]) for e in got["entries"]] == [
        ("Nine Winters", "Tom Bell", False), ("The Salt Road: A Life of Tides", "Ina Marsh", False), ("Low Water", "J. R. Hale", True)]
    salt = got["entries"][1]
    assert salt["said"][0]["text"] == "Her book The Salt Road: A Life of Tides by Ina Marsh is the one I give people." and salt["said"][0]["chapter"] == "Tides"
    assert len(salt["said"]) == 2 and salt["books"] == 1 and salt["owned"] is None
    own = bench.add(story(bench.tmp / "b.epub", LIGHT, "The Salt Road", "Ina Marsh"))
    web.post("/api/ideas/reclist/no", json={"title": "Nine Winters", "author": "Tom Bell"})
    got = web.get("/api/ideas/reclist/list")
    assert [(e["title"][:13], e["owned"]) for e in got["entries"]] == [("The Salt Road", own), ("Low Water", None)]
    web.post("/api/ideas/reclist/no", json={"title": "Nine Winters", "author": "Tom Bell", "undo": True})
    assert len(web.get("/api/ideas/reclist/list")["entries"]) == 3
    bench.lib.delete([book])
    assert not web.get("/api/ideas/reclist/list")["entries"]


def test_the_reading_list_stops_where_the_person_has(bench):
    book = bench.add(story(bench.tmp / "a.epub", ESSAYS, "Notes from the Shore", "Ada Quill"))
    bench.send(book)
    bench.read_to(book, 40)
    bench.sync()
    got = bench.client().get("/api/ideas/reclist/list")
    assert [e["author"] for e in got["entries"]] == ["Ina Marsh"] and got["unread"][0]["more"] == 3 and "Bell" not in json.dumps(got)
    bench.lib.update(book, {"status": "read"})
    got = bench.client().get("/api/ideas/reclist/list")
    assert len(got["entries"]) == 3 and not got["unread"]


def test_two_books_of_one_series(bench):
    """'Tides: The Flood' isn't 'Tides: The Ebb', in the list or among the person's own books."""
    essay = [("One", [f"<p>I recommend the novel <i>Tides: The {t}</i> by Ina Marsh.</p>" for t in ("Flood", "Ebb")] + [PAD])]
    book = bench.add(story(bench.tmp / "a.epub", essay, "Notes from the Shore"))
    own = bench.add(story(bench.tmp / "b.epub", LIGHT, "Tides: The Flood", "Ina Marsh"))
    web = bench.client()
    got = web.put("/api/ideas/reclist/whole", json={"ids": [book]})["entries"]
    assert {e["title"]: e["owned"] for e in got} == {"Tides: The Flood": own, "Tides: The Ebb": None}
    ask = lambda t: [b["id"] for b in web.call("GET", "/api/ideas/reach/ask", query_string={"title": t, "author": "Ina Marsh"})["owned"]]  # noqa: E731
    assert not ask("Tides: The Ebb") and ask("Tides: The Flood") == ask("Tides") == ask("Tides: A Novel") == [own]


# -- can I read this on my Kindle ----------------------------------------------------------------------------

class Shelf(BookSource):
    id, name, home = "shelf", "Test Shelf", "https://example.org/"

    def __init__(self, found, files=None, id="shelf"):
        self.found, self.files, self.asked, self.fetched, self.id = found, files or {}, [], [], id

    def search(self, query):
        self.asked.append(query)
        return [Found(**f) for f in self.found]

    def fetch(self, book, dest, progress):
        self.fetched.append(book.where)
        if book.where not in self.files:
            raise QuireError("Test Shelf couldn't be reached.")
        shutil.copyfile(self.files[book.where], dest)


def library(died):
    def get(url, limit):
        assert url.startswith("https://openlibrary.org/")
        if "/search.json" in url:
            return json.dumps({"docs": [{"title": "The Salt Road", "author_name": ["Ina Marsh"], "author_key": ["OL12A"], "first_publish_year": 1921}]}).encode()
        return json.dumps({"death_date": died} if died else {"birth_date": "1880"}).encode()
    return get


def test_owned_first_and_nothing_goes_online(bench):
    book = bench.add(story(bench.tmp / "a.epub", LIGHT, "The Salt Road: A Novel", "Ina Marsh"))
    web, shelf = bench.client(), Shelf([])
    bench.s.finder._built_in = [shelf]
    ask = lambda **q: web.call("GET", "/api/ideas/reach/ask", query_string=q)  # noqa: E731
    for q in ({"title": "salt road"}, {"title": "The Salt Road", "author": "Marsh"}, {"title": "the salt road by ina marsh"}, {"title": "Ina Marsh"}, {"author": "Ina Marsh"}):
        assert [b["id"] for b in ask(**q)["owned"]] == [book], q
    for q in ({"title": "salt"}, {"title": "The Salt Road", "author": "Tom Bell"}, {"title": "Nine Winters"}, {"title": "salt road map"}):
        assert not ask(**q)["owned"], q
    got = ask(title="Salt & Road", author="Ina Marsh")
    assert got["country"] == "the UK" and "outside the US" in got["links"]["borrow"]["text"] and "Salt%20%26%20Road%20Ina%20Marsh" in got["links"]["buy"][0]["url"]
    assert all(x["url"].startswith("https://") for x in [*got["links"]["buy"], *got["links"]["borrow"]["to"]]) and not shelf.asked
    web.call("GET", "/api/ideas/reach/ask", expect=400)


def test_what_a_kindle_makes_of_the_copy(bench):
    idea = bench.s.ideas.all["reach"]
    how = lambda *kinds: idea.how({"id": 1, "title": "T", "authors": [], "formats": [{"format": f, "drm": d} for f, d in kinds]})  # noqa: E731
    assert how(("epub", False))["state"] == how(("azw3", False), ("epub", True))["state"] == "yes" and "PDF" in how(("pdf", False))["text"]
    assert how(("kfx", False))["state"] == "maybe" and "account" in how(("azw3", True))["text"]
    assert how(("epub", True))["state"] == "locked" and "not on a Kindle" in how(("epub", True))["text"] and how()["state"] == "no"


@pytest.mark.parametrize("died, state, words", [("3 May 1938", "free", "died in 1938"), ("1990", "not", "end of 2060"), (None, "unknown", "doesn't say")])
def test_free_or_not(bench, monkeypatch, died, state, words):
    monkeypatch.setattr(online, "_get", library(died))
    shelf = Shelf([{"title": "The Salt Road", "authors": ["Ina Marsh"], "where": "1"}, {"title": "Salt", "authors": ["Tom Bell"], "where": "2"}])
    bench.s.finder._built_in = [shelf]
    got = bench.client().post("/api/ideas/reach/online", json={"title": "The Salt Road", "author": "Ina Marsh"})
    assert [r["title"] for r in got["results"]] == ["The Salt Road"] and got["copyright"]["state"] == state and words in got["copyright"]["text"] and shelf.asked == ["The Salt Road Ina Marsh"]


def test_offline_and_other_countries(bench):
    web = bench.client()
    got = web.post("/api/ideas/reach/online", json={"title": "The Salt Road"})
    assert got["copyright"]["state"] == "unknown" and "couldn't be reached" in got["copyright"]["text"]
    web.put("/api/ideas/reach/settings", json={"country": "us", "library": "https://books.example.org/find?q={words}"})
    got = web.get("/api/ideas/reach/ask?title=Low Water")
    assert got["links"]["borrow"]["to"][0]["url"] == "https://books.example.org/find?q=Low%20Water" and "amazon.com/" in got["links"]["buy"][0]["url"]
    for bad in ({"country": "xx"}, {"country": "uk", "library": "javascript:{words}"}, {"country": "uk", "library": "https://a.org/"}):
        web.put("/api/ideas/reach/settings", json=bad, expect=400)
    book = {"writers": [{"name": "Ina Marsh", "died": 1960, "born": None}], "more": False, "published": 1930}
    assert [reach.verdict(book, c, 2026)["state"] for c in ("uk", "us", "ca")] == ["not", "free", "free"]
    assert reach.verdict({**book, "published": 1931}, "us", 2026)["state"] == "not" and reach.verdict(None, "uk")["state"] == "unknown"


def test_no_confident_answer_from_doubtful_dates(bench, monkeypatch):
    life = {"birth_date": "1950"}

    def get(url, limit):
        docs = [{"title": "Low Water", "author_name": ["Ina Marsh", "Tom Bell"], "author_key": ["OL12A", "odd"], "first_publish_year": 1901}]
        return json.dumps({"docs": docs} if "/search.json" in url else life).encode()
    monkeypatch.setattr(online, "_get", get)
    idea = bench.s.ideas.all["reach"]
    assert reach.verdict(idea.facts("Low Water", "Ina Marsh"), "us", 2026)["state"] == "unknown"  # out before its author was born
    life = {"death_date": "1930"}
    assert reach.verdict(idea.facts("Ina Marsh", ""), "us", 2026)["state"] == "unknown"  # a name, not a title
    assert reach.verdict(idea.facts("Low Water", "Ina Marsh"), "uk", 2026)["state"] == "unknown"  # nothing is known of the second author
    web = bench.client()
    assert "\u201cLow Water\u201d by Ina Marsh" in web.post("/api/ideas/reach/online", json={"title": "Low Water"})["copyright"]["text"]
    book = {"writers": [{"name": "Ina Marsh", "died": 1950, "born": None}], "more": False, "published": 1930}
    assert "Spain" in reach.verdict(book, "eu", 2026)["text"] and "Spain" not in reach.verdict(book, "uk", 2026)["text"]

    def cut(*_):
        raise IncompleteRead(b"")
    monkeypatch.setattr(online, "_get", cut)
    assert web.post("/api/ideas/reach/online", json={"title": "Low Water"})["copyright"]["state"] == "unknown"


# -- pick your translator ------------------------------------------------------------------------------------------

SCENE = {
    "Ina Marsh": "Old Vasko Dremin woke before the bells of Karsk and lay listening to the river under its ice. His daughter Milena had not come home, and the lamp in the passage was still burning. ",
    "Tom Bell": "Before the Karsk bells had begun, the aged Vasko Dremin was awake, listening to the river beneath the ice. Milena, his daughter, had not returned; in the passage the lamp burned on. ",
    "Ada Quill": "Vasko Dremin, an old man, lay awake. The bells of Karsk had not yet rung. Under its ice the river was moving, and he listened. Milena was not home. The passage lamp was burning still. ",
}


def translation(path, name, front, role=True, title="The Frozen River"):
    then = "Dremin counted the hours in the voice of the water while Milena stayed away from Karsk, and the lamp burned lower by the door. " * 12
    story(path, [*front, ("Chapter 1", [SCENE[name], then]), ("Chapter 2", ["In the morning the carter brought news from the mill. " * 20])], title, "Oleg Sarn")
    if role:
        import zipfile
        with zipfile.ZipFile(path) as z:
            parts = {n: z.read(n) for n in z.namelist()}
        with zipfile.ZipFile(path, "w") as z:
            for n, data in parts.items():
                if n.endswith(".opf"):
                    data = data.replace(b"</metadata>", f'<dc:contributor xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf" opf:role="trl">{name}</dc:contributor></metadata>'.encode())
                z.writestr(n, data)
    return path


@pytest.fixture
def classics(bench):
    essay = "This novel was much admired by critics, who found in it a study of patience and of weather. Its author lived abroad for many years and seldom gave interviews. " * 8
    files = {"1": translation(bench.tmp / "1.epub", "Ina Marsh", [("Preface", [essay])]),
             "2": translation(bench.tmp / "2.epub", "Tom Bell", [("Sarn and His Critics", [essay]), ("The Life", [essay[40:]])], role=False),
             "3": translation(bench.tmp / "3.epub", "Ada Quill", [])}
    row = lambda n, name, title="The Frozen River": {"title": title, "authors": ["Oleg Sarn"], "language": "en", "where": n,  # noqa: E731
                                                    "summary": f"A novel, translated from the original by {name}." if name else ""}
    shelf = Shelf([row("1", "Ina Marsh"), row("2", "Tom Bell", "The Frozen River of Oleg Sarn: A Novel"), row("3", "Ada Quill"), row("4", "Ina Marsh"),
                   row("5", ""), {**row("6", "Jo Hale"), "language": "de"}], files)
    bench.s.finder._built_in = [shelf]
    bench.shelf = shelf
    return bench


def ready(bench, web, token):
    bench.done()
    got = web.get(f"/api/ideas/translator/set/{token}")
    assert got["state"] == "done", got
    return got


def test_translations_side_by_side(classics):
    bench, web = classics, classics.client()
    keys = [r["key"] for r in web.get("/api/find?q=frozen river")["results"]]
    (work,) = web.post("/api/ideas/translator/groups", json={"keys": [*keys, "gone"]})["works"]
    assert len(work["keys"]) == 3 and work["author"] == "Oleg Sarn" and not bench.shelf.fetched  # one each, and nothing downloaded yet
    got = ready(bench, web, web.post("/api/ideas/translator/start", json=work)["token"])
    assert sorted(bench.shelf.fetched) == ["1", "2", "3"] and [v["letter"] for v in got["versions"]] == ["A", "B", "C"]
    for v in got["versions"]:
        assert not v["problem"] and "Dremin" in v["text"][0] and "critics" not in " ".join(v["text"]) and 200 < len(" ".join(v["text"]).split()) < 380
    assert not any(n in json.dumps(got) for n in ("Marsh", "Bell", "Quill")) and not bench.lib.search()["total"]
    n = next(v["n"] for v in got["versions"] if v["text"][0].startswith("Before the Karsk"))
    path = f"/api/ideas/translator/set/{got_token(bench)}"
    job = web.post(f"{path}/pick", json={"n": n}, expect=202)["job"]
    bench.done()
    result = bench.s.jobs.get(job["id"]).results[0]
    assert result["result"] == "added" and bench.lib.search()["total"] == 1 and len(bench.shelf.fetched) == 3  # from the file that was here
    after = web.get(path)
    assert after["picked"] == n and after["versions"][n]["by"] == "Tom Bell" and {v["by"] for v in after["versions"]} == {"Tom Bell", "Ina Marsh", "Ada Quill"}
    bench.send(result["book"])
    assert bench.file_of(result["book"])
    web.post(f"{path}/pick", json={"n": 9}, expect=400)
    web.post("/api/ideas/translator/set/none/pick", json={"n": 0}, expect=400)


def got_token(bench):
    return list(bench.s.ideas.all["translator"].sets)[-1]


def test_other_translations_of_a_book_you_have(classics):
    bench, web = classics, classics.client()
    book = bench.add(translation(bench.tmp / "own.epub", "Ina Marsh", []))
    assert web.get(f"/api/books/{book}")["x"]["translator"] == {"by": "Ina Marsh"}
    found = web.post("/api/ideas/translator/look", json={"book": book})
    assert len(found["keys"]) == 2 and len(bench.shelf.asked) == 1  # not the one they have
    del bench.shelf.files["3"]
    got = ready(bench, web, web.post("/api/ideas/translator/start", json={"keys": found["keys"], "books": [book], "title": found["title"]})["token"])
    assert sorted(bool(v["problem"]) for v in got["versions"]) == [False, False, True]
    bad = next(v["n"] for v in got["versions"] if v["problem"])
    web.post(f"/api/ideas/translator/set/{got_token(bench)}/pick", json={"n": bad}, expect=400)


def test_the_choice_never_joins_another_translation(classics):
    """The person's own AZW3 by Ina Marsh must not gain an EPUB by somebody else, which Quire would then send instead."""
    from quire import convert, formats
    bench, web = classics, classics.client()
    epub = translation(bench.tmp / "own.epub", "Ina Marsh", [])
    convert.convert(epub, "epub", bench.tmp / "own.azw3", "azw3", formats.read(epub, "epub", epub.name))
    own = bench.add(bench.tmp / "own.azw3")
    keys = [r["key"] for r in web.get("/api/find?q=frozen river")["results"]][1:3]
    ready(bench, web, web.post("/api/ideas/translator/start", json={"keys": keys})["token"])
    for _ in range(2):  # the second time it is already here
        job = web.post(f"/api/ideas/translator/set/{got_token(bench)}/pick", json={"n": 0}, expect=202)["job"]
        (result,) = bench.done(bench.s.jobs.get(job["id"]))
        assert result["book"] != own and [f["format"] for f in bench.lib.book(own)["formats"]] == ["azw3"] and bench.lib.search()["total"] == 2


def test_who_translated_it():
    name = lambda t: translator.credited(t, True)  # noqa: E731
    assert name("Translated by Tom Bell") == name("TRANSLATED BY TOM BELL") == name("translated from the Russian by Tom Bell") == "Tom Bell"
    assert name("First published 1911. This edition translated by Tom Bell.") == "Tom Bell"
    assert not name("The letter had been translated for me by Monsieur Dupont.")
    key = translator.work_key
    assert key("Faust: Part One", "G") != key("Faust: Part Two", "G") and key("Faust [part 1]", "G") == key("Faust: Part One", "G")


def test_two_books_in_the_library(classics):
    bench, web = classics, classics.client()
    a = bench.add(translation(bench.tmp / "x.epub", "Ina Marsh", [("Preface", [PAD * 6])]))
    b = bench.add(translation(bench.tmp / "y.epub", "Ada Quill", [], role=False, title="Winter Water"))
    got = ready(bench, web, web.post("/api/ideas/translator/start", json={"books": [a, b]})["token"])
    assert all("Dremin" in v["text"][0] for v in got["versions"]) and not bench.shelf.asked
    assert web.post(f"/api/ideas/translator/set/{got_token(bench)}/pick", json={"n": 0})["book"] in (a, b)
    for bad in ({"books": [a]}, {"books": [a, 999]}, {"books": ["x", "y"]}, {}):
        web.post("/api/ideas/translator/start", json=bad, expect=400)


def test_gutenberg_names_its_translators(bench, tmp_path):
    from quire.sources import Gutenberg
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Text#", "Type", "Issued", "Title", "Language", "Authors", "Subjects"])
    for n, who in ((1, "Marsh, Ina, 1850-1920"), (2, "Bell, Tom [Translator]; Hale, Jo"), (3, "")):
        w.writerow([n, "Text", "2001", "The Frozen River", "en", "Sarn, Oleg, 1820-1881; " + (who if "[" in who or not who else who + " [Translator]"), "Fiction"])
    (tmp_path / "g").mkdir()
    with gzip.open(tmp_path / "g" / "gutenberg.csv.gz", "wt", encoding="utf-8", newline="") as f:
        f.write(out.getvalue())
    bench.s.finder._built_in = [Gutenberg(tmp_path / "g")]
    keys = [r["key"] for r in bench.s.finder.search("frozen river")["results"]]
    idea = bench.s.ideas.all["translator"]
    assert sorted(idea.named(k)[1] for k in keys) == ["", "Ina Marsh", "Tom Bell"] and len(idea.works(keys)[0]["keys"]) == 2


def test_openings_of_awkward_books():
    from quire.booktext import BookText, Passage
    assert translator.openings(BookText([])) == []
    one = translator.openings(BookText([Passage(0, 0, "word " * 5000, "p")]))
    assert len(" ".join(one[0][1]).split()) <= 252
    cjk = translator.openings(BookText([Passage(0, 0, "雨の日の灯台には誰も来なかった。" * 200, "p")]))
    assert 200 < len("".join(cjk[0][1])) < 700
    assert translator.aligned([[], cjk, []]) == [[], cjk[0][1], []]


def test_the_words_follow_the_house_style():
    for idea in (passages.Passages, reclist.Reclist, reach.Reach, translator.Translator):
        for text in (idea.label, idea.what, idea.off):
            assert not re.search("[\u2014\u2192\u00b7!]", text)
