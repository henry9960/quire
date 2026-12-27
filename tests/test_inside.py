"""Searching inside every book at once."""
import time
import zipfile

import pytest
from helpers import epub

from quire import inside
from quire.library import Library
from quire.service import Service


def book(path, title, chapters, author="Ada Marsh"):
    """An EPUB with these chapters: {title: [paragraph, ...]}."""
    epub(path, title, author, chapters=len(chapters), paragraphs=1)
    with zipfile.ZipFile(path) as z:
        files = {i: z.read(i) for i in z.infolist()}
    with zipfile.ZipFile(path, "w") as z:
        for info, data in files.items():
            for n, (name, paragraphs) in enumerate(chapters.items()):
                if info.filename.endswith(f"/ch{n}.xhtml"):
                    data = (f'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>{name}</title></head><body><h1>{name}</h1>'
                            + "".join(f"<p>{p}</p>" for p in paragraphs) + "</body></html>").encode()
            z.writestr(info, data)
    return path


def read(service):
    """Wait until every book has been read."""
    service.study()
    end = time.monotonic() + 20
    while time.monotonic() < end:
        if set(service.lib.ids()) == set(service.inside.sources()):
            return
        time.sleep(.02)
    raise AssertionError("the books weren't read")


@pytest.fixture
def service(tmp_path):
    s = Service(Library(tmp_path / "lib"))
    s.lib.add_file(book(tmp_path / "a.epub", "Harbour", {"One": ["The old lighthouse keeper slept.", "Nothing here."], "Two": ["A keeper of bees, and no lighthouse in sight.", "Don’t wake the café owner."]}))
    s.lib.add_file(book(tmp_path / "b.epub", "Lighthouse Cooking", {"Soup": ["Salt the water early."], "Bread": ["The keeper likes bread.", "Keep the oven hot. 灯台のそばで待つ。"]}, "Ben Oduya"))
    read(s)
    yield s
    s.close()


def names(got):
    return [b["title"] for b in got["books"]]


def test_words_in_a_row_come_first(service):
    got = inside.find(service, "lighthouse keeper", "")
    assert names(got) == ["Harbour"] and got["reading"] == 0
    assert got["books"][0]["count"] == 1 and got["books"][0]["places"][0]["text"] == ["The old ", "lighthouse keeper", " slept."]
    apart = inside.find(service, "bees lighthouse", "")["books"][0]["places"][0]
    assert [t for i, t in enumerate(apart["text"]) if i % 2] == ["bees", "lighthouse"]


def test_sentences_come_before_headings(service, tmp_path):
    long = "It was only much later that the harbour pilots understood what the marmalade had been for, and by then nobody minded."
    service.lib.add_file(book(tmp_path / "d.epub", "Jam", {"Marmalade": ["Marmalade", "Marmalade, 12", "Marmalade, 14", long]}))
    read(service)
    found = inside.find(service, "marmalade", "")["books"][0]
    assert found["count"] == 5 and "".join(found["places"][-1]["text"]).endswith("nobody minded.")


def test_accents_quotes_and_half_typed_words(service):
    for query in ("cafe own", "don't wake", "Don’t WAKE the caf"):
        assert names(inside.find(service, query, "")) == ["Harbour"], query
    assert names(inside.find(service, '"salt the water"', "")) == ["Lighthouse Cooking"]
    assert names(inside.find(service, "灯台", "")) == ["Lighthouse Cooking"]
    for odd in ("ke", "", "???", '"', 'keeper" OR "x', "NEAR(", "zebra", "* ^ keeperr"):
        assert inside.find(service, odd, "")["total"] == 0, odd


def test_only_in_the_books_that_are_shown(service):
    assert set(names(inside.find(service, "keeper", ""))) == {"Harbour", "Lighthouse Cooking"}
    assert names(inside.find(service, "keeper", 'author:"Ben Oduya"')) == ["Lighthouse Cooking"]
    assert names(inside.find(service, "keeper author:ada", "")) == ["Harbour"]


def test_opens_at_the_words(service):
    b = inside.find(service, "keeper bees", "")["books"][0]
    at = inside.place(service, b["id"], b["places"][0]["n"], "keeper bees")
    assert at["spine"] == 1 and at["letters"] == len("TwoA") and at["length"] == len("keeper")
    assert "percent" in inside.place(service, b["id"], 9999, "keeper")


def test_a_book_that_goes_or_comes(service, tmp_path):
    first = next(b["id"] for b in service.lib.search("harbour")["books"])
    service.lib.delete([first])
    assert names(inside.find(service, "lighthouse keeper", "")) == []
    service.lib.add_file(book(tmp_path / "c.epub", "Later", {"One": ["A lighthouse keeper again."]}))
    assert inside.find(service, "lighthouse keeper", "")["reading"] == 1
    read(service)
    assert names(inside.find(service, "lighthouse keeper", "")) == ["Later"]


def test_a_damaged_index_is_made_again(tmp_path):
    path = tmp_path / "inside.db"
    path.write_bytes(b"not a database, and longer than the hundred bytes of a header" * 4)
    index = inside.Inside(path)
    assert index.sources() == {}
    index.close()
    index.close()
    assert index.search(["x"], {1})["total"] == 0


def test_the_page_asks(service):
    from quire.server import create_app
    c = create_app(service, "secret").test_client()
    c.get("/?t=secret", base_url="http://127.0.0.1")
    ask = lambda path, **q: c.get(path, query_string=q, base_url="http://127.0.0.1", headers={"X-Quire": "1"}).get_json()  # noqa: E731
    b = ask("/api/inside", q="lighthouse keeper")["books"][0]
    assert ask("/api/inside", q="keeper", book=b["id"])["books"][0]["count"] == 2
    assert ask("/api/inside/place", q="lighthouse keeper", book=b["id"], n=b["places"][0]["n"])["spine"] == 0
    assert "error" in ask("/api/inside/place", q="keeper", book=999, n=0)
