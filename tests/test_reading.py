"""The reading list: books to read, and the person's own lists."""
import pytest
from helpers import epub

from quire.library import Library
from quire.util import QuireError


@pytest.fixture
def lib(tmp_path):
    library = Library(tmp_path / "lib")
    yield library
    library.close()


@pytest.fixture
def books(lib, tmp_path):
    return [lib.add_file(epub(tmp_path / f"{t}.epub", title=t))["book"] for t in ("One", "Two", "Three")]


def test_the_parts_of_the_reading_list(lib, books):
    one, two, three = books
    lib.update(one, {"status": "want"})
    lib.update(two, {"status": "read"})
    club = lib.save_list(None, "  Book   club ")
    lib.put_on_list(club, [one, three, 999])
    got = lib.reading_list()
    assert [(p.get("key") or p["name"], p["total"], sorted(p["ids"])) for p in got["parts"]] == [
        ("reading", 0, []), ("want", 2, [one, three]), ("read", 1, [two]), ("Book club", 2, [one, three])]
    assert sorted(b["id"] for b in got["books"]) == sorted(books)  # each once
    assert lib.ids(f'list:"{club}"') == [one, three] and lib.book(one)["lists"] == [club]
    assert lib.facets()["lists"] == [{"id": club, "name": "Book club", "count": 2}]


def test_opening_a_wanted_book_makes_it_one_being_read(lib, books):
    lib.update(books[0], {"status": "want"})
    lib.set_position(books[0], 0, .2, 5)
    assert lib.book(books[0])["status"] == "reading"
    lib.update(books[1], {"status": "want"})
    lib.set_kindle(books[1], 12, 12, "2026-12-26T10:00:00+00:00")
    assert lib.book(books[1])["status"] == "reading"


def test_the_book_read_last_comes_first(lib, books):
    for b in books:
        lib.set_position(b, 0, .2, 5)
    lib.db.execute("UPDATE positions SET updated='2099-01-01T00:00:00+00:00' WHERE book=?", (books[0],))
    assert lib.reading_list()["parts"][0]["ids"][0] == books[0]


def test_lists_are_named_emptied_and_deleted(lib, books):
    a, b = lib.save_list(None, "Summer"), lib.save_list(None, "Winter")
    for ident, name in ((None, "summer"), (b, "SUMMER"), (None, "  "), (999, "New")):
        with pytest.raises(QuireError):
            lib.save_list(ident, name)
    assert lib.save_list(a, "SUMMER") == a
    lib.put_on_list(a, books)
    lib.put_on_list(a, books[:1], into=False)
    assert lib.lists()[0]["count"] == 2
    lib.delete_list(a)
    assert [x["name"] for x in lib.lists()] == ["Winter"] and lib.search()["total"] == 3
    with pytest.raises(QuireError):
        lib.put_on_list(a, books)


def test_a_deleted_book_comes_back_onto_its_lists(lib, books):
    stays, goes = lib.save_list(None, "Stays"), lib.save_list(None, "Goes")
    for x in (stays, goes):
        lib.put_on_list(x, books[:1])
    tokens = lib.delete(books[:1])["tokens"]
    lib.delete_list(goes)
    got = lib.restore(tokens)
    assert not got["errors"] and lib.book(got["ids"][0])["lists"] == [stays]


def test_what_is_being_read_starts_with_the_one_nearest_its_end(lib, books):
    one, two, three = books
    for b in books:
        lib.update(b, {"status": "reading"})
    ids = lambda **k: lib.reading_list(**k)["parts"][0]["ids"]  # noqa: E731
    lib.set_position(two, 0, .2, 40)
    lib.set_position(three, 0, .2, 75.5)
    lib.set_position(one, 0, .2, 5)  # read last, but it has the longest way to go
    assert ids() == [three, two, one] and ids(most=2) == [three, two]
    assert lib.reading_list(most=2)["parts"][0]["total"] == 3
    lib.set_position(one, 0, .2, 90)
    assert ids() == [one, three, two]


def test_lists_stay_in_the_order_they_were_put_in(lib):
    a, b, c = (lib.save_list(None, x) for x in "ABC")
    lib.order_lists([c, a, b])
    d = lib.save_list(None, "D")
    lib.delete_list(a)
    assert [x["id"] for x in lib.lists()] == [c, b, d] == [x["id"] for x in lib.facets()["lists"]]


def test_a_book_is_new_until_it_is_opened(lib, books):
    assert all(lib.book(b)["new"] for b in books)
    lib.seen(books[0])
    lib.db.execute("UPDATE fresh SET since=since-32*86400 WHERE book=?", (books[1],))
    assert [lib.book(b)["new"] for b in books] == [False, False, True]
    lib.delete(books)
    assert lib.db.execute("SELECT count(*) FROM fresh").fetchone()[0] == 0


def test_folders_count_everything_that_waits(lib, books):
    """Only the latest books come along, but a folder says how many are in it."""
    shelf = lib.save_category(None, "Work", "blue", None)
    lib.shelve(shelf, books)
    want = next(p for p in lib.reading_list()["parts"] if p.get("key") == "want")
    assert sorted(want["folders"][shelf]) == sorted(books)


def test_books_say_which_lists_they_are_on(lib, books):
    """The page where books are picked for a list marks those that are on it already."""
    club, later = lib.save_list(None, "Club"), lib.save_list(None, "Holiday")
    lib.put_on_list(later, books[:1])
    lib.put_on_list(club, books[:2])
    on = {b["id"]: b["lists"] for b in lib.search("")["books"]}
    assert [on[i] for i in books[:3]] == [[club, later], [club], []]
