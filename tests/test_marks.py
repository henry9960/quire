"""Highlights, bookmarks, search and look-ups in Quire's own reader."""
import json

import pytest
from helpers import epub

from quire import clippings, marks, online
from quire.library import Library
from quire.server import create_app
from quire.service import Service
from quire.sidecar import letters
from quire.util import QuireError

H = {"X-Quire": "1"}


@pytest.fixture
def service(tmp_path):
    s = Service(Library(tmp_path / "lib"))
    s.lib.add_file(epub(tmp_path / "a.epub"))
    yield s
    s.close()


@pytest.fixture
def web(service):
    c = create_app(service, "secret").test_client()
    c.get("/?t=secret")
    return c


def test_a_highlight_is_kept_where_it_was_made(service, web):
    (book,) = service.lib.ids()
    mark = {"kind": "highlight", "spine": 2, "letters": 40, "length": 12, "percent": 41.5, "text": "Words from it", "colour": "green"}
    made = web.post(f"/api/read/{book}/marks", headers=H, json=mark | {"note": "Mine"}).json["mark"]
    assert {k: made[k] for k in ("spine", "letters", "length", "text", "colour", "note", "own")} == {"spine": 2, "letters": 40, "length": 12, "text": "Words from it", "colour": "green", "note": "Mine", "own": True}
    assert web.put(f"/api/marks/{made['id']}", headers=H, json={"colour": "pink"}).status_code == 200
    assert [(m["note"], m["colour"]) for m in service.lib.placed(book)] == [("Mine", "pink")]
    assert [(m["text"], m["note"]) for m in clippings.paired(service.lib.clippings(book))] == [("Words from it", "Mine")]  # as the Highlights page and exports have it
    for c in service.lib.clippings(book):  # the note leads there too
        assert web.get(f"/api/clippings/{c['id']}/place", headers=H).json["spine"] == 2
    web.put(f"/api/marks/{made['id']}", headers=H, json={"note": " "})
    assert service.lib.placed(book)[0]["note"] == "" and len(service.lib.clippings(book)) == 1

    # it comes back with its book
    tokens = service.lib.delete([book])
    assert service.lib.placed(book) == []
    service.lib.restore(tokens["tokens"])
    (book,) = service.lib.ids()
    assert service.lib.placed(book)[0]["colour"] == "pink"
    web.delete(f"/api/marks/{made['id']}", headers=H)
    assert service.lib.placed(book) == service.lib.clippings(book) == []

    for wrong in ({"colour": "red"}, {"kind": "note"}, {"spine": -1}, {"text": ""}, {"percent": "nan"}, {"letters": "x"}, {"kind": "bookmark"}):
        assert web.post(f"/api/read/{book}/marks", headers=H, json=mark | wrong).status_code == 400


def test_highlights_from_a_kindle_are_shown_in_the_text_but_not_changed(service, web):
    (book,) = service.lib.ids()
    service.add_clippings("The Test Book (Zo\u00eb \u00dcn\u00efcode)\r\n- Your Highlight on page 3 | location 40-42 | Added on Friday\r\n\r\nParagraph 7 of chapter 3: \u201cna\u00efve\u201d caf\u00e9\r\n==========\r\n".encode())
    got = web.get(f"/api/read/{book}/more", headers=H).json
    (m,) = got["marks"]
    from quire.epub import Epub
    with Epub(service.readable(book)[0]) as b:
        assert letters(marks.shown(b, m["spine"]))[m["letters"]:m["letters"] + m["length"]] == "Paragraph7ofchapter3na\u00efvecaf\u00e9"
    assert not m["own"] and len(got["words"]) == 5 and min(got["words"]) > 100 and got["speed"] > 0
    assert web.delete(f"/api/marks/{m['id']}", headers=H).status_code == 400 and service.lib.clippings(book)


def test_searching_a_book(service):
    (book,) = service.lib.ids()
    got = marks.search(service, book, "paragraph 7  of CHAPTER 3")
    assert got["total"] == 1 and got["found"][0]["spine"] == 3 and got["found"][0]["hit"] == "Paragraph 7 of chapter 3" and got["found"][0]["chapter"] == "Chapter 3"
    many = marks.search(service, book, "it goes on", most=10)
    assert many["total"] == 300 and len(many["found"]) == 10
    assert marks.search(service, book, " .* ")["total"] == 0 == marks.search(service, book, "")["total"]


def test_what_a_word_means(monkeypatch):
    asked = []

    def get(url, limit):
        asked.append(url)
        if "wiktionary" in url and url.endswith("/run"):
            return json.dumps({"en": [{"partOfSpeech": "Symbol", "definitions": [{"definition": "no"}]}, {"partOfSpeech": "Verb", "definitions": [{"definition": "To move <b>swiftly</b> &amp; far."}, {"definition": ""}]}]}).encode()
        if "wikipedia" in url:
            return json.dumps({"type": "standard", "title": "Oslo", "extract": "The capital of Norway."}).encode()
        raise online.urllib.error.HTTPError(url, 404, "no", None, None)
    monkeypatch.setattr(online, "_get", get)
    assert marks.meaning(" Run, ")["meanings"] == [{"kind": "Verb", "text": "To move swiftly & far."}] and len(asked) == 2
    assert marks.meaning("Oslo")["about"] == "The capital of Norway."
    assert "a%2Fb%3Fc" in (marks.meaning("a/b?c"), asked[-1])[1]
    with pytest.raises(QuireError):
        marks.meaning("\u2026")
