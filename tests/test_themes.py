"""Sorting books into themes."""
import pytest
from helpers import epub

from quire.library import Library
from quire.server import create_app
from quire.service import Service
from quire.themes import NAMES, themes


@pytest.mark.parametrize("title, labels, first", [
    ("Emma", ["Classics", "Fiction"], {"Fiction", "Classics"}),
    ("Dune", ["Science fiction", "FICTION / Science Fiction / General"], {"Sci-fi"}),
    ("The Selfish Gene", ["Evolution (Biology)"], {"Science"}),
    ("Bowling Alone", ["Social change", "Sociology"], {"Sociology"}),
    ("Cracking the PM Interview: How to Land a Product Manager Job in Technology", [], {"Product management", "Careers", "Technology"}),
    ("Something", ["Consumer satisfaction, 1994", "New York Times bestseller"], set()),
])
def test_themes_come_from_the_words_of_a_book(title, labels, first):
    found = themes(title, labels)
    assert first <= set(found) if first else "Fiction" not in found
    assert len(found) <= 3 and set(found) <= set(NAMES)


def test_a_story_full_of_something_is_not_about_it():
    text = "The wolf went through the forests by the castle and used magic on the species there. " * 900
    assert "Nature" not in themes("The Tale", ["Fiction"], "", text) and "Fantasy" in themes("The Tale", ["Fiction"], "", text)


def test_a_book_keeps_its_category_when_themes_replace_its_tags(tmp_path):
    s = Service(Library(tmp_path / "lib"))
    try:
        book = s.lib.add_file(epub(tmp_path / "a.epub"))["book"]
        s.lib.update(book, {"title": "Dune", "tags": ["FICTION / Science Fiction / General"]})
        work = s.lib.save_category(None, "Space", "blue", None)
        s.lib.place_tags(["FICTION / Science Fiction / General"], work)
        web = create_app(s, token="t").test_client()
        web.get("/?t=t")
        send = {"headers": {"X-Quire": "1", "Origin": "http://localhost"}}
        (got,) = web.post("/api/themes/suggest", json={"ids": [book]}, **send).get_json()["books"]
        assert "Sci-fi" in got["themes"] and got["tags"] == ["FICTION / Science Fiction / General"]
        assert web.post("/api/themes", json={"books": [{"id": book, "themes": ["Not one"]}]}, **send).status_code == 400
        assert web.post("/api/themes", json={"books": [{"id": book, "themes": ["Sci-fi"]}], "later": True}, **send).get_json() == {"ok": True}
        assert s.lib.book(book)["tags"] == ["Sci-fi"] and s.lib.categories()[0]["count"] == 1
        assert s.lib.setting("themes") is True
    finally:
        s.close()
