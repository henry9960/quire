"""Looking for a book in Open Library, and what is left out of descriptions."""
import json
import threading
import time
import urllib.parse

import pytest
from helpers import epub

from quire import online
from quire.devices.manager import DeviceManager
from quire.library import Library
from quire.server import create_app
from quire.service import Service
from quire.util import QuireError, without_credits


@pytest.fixture
def service(tmp_path):
    lib = Library(tmp_path / "lib")
    s = Service(lib, devices=DeviceManager(lambda: [], mtp=False, drives=False))
    yield s
    s.close()
    lib.close()


DOCS = {"docs": [
    {"key": "/works/OL9W", "title": "Summary of Dune", "author_name": ["Quick Reads"]},
    {"key": "/works/OL1W", "title": "Dune", "author_name": ["Frank Herbert"], "cover_i": 5, "ratings_average": 4.31, "ratings_count": 200, "already_read_count": 9, "subject": ["Science fiction"], "first_publish_year": 1965},
    {"key": "/works/OL2W", "title": "Othello", "author_name": ["William Shakespeare"], "cover_i": 6},
    {"key": "../../evil", "title": "Dune"}, {"key": "/works/OL3W"}, "nonsense"]}


def test_books_come_with_ratings_and_strays_are_left_out(monkeypatch):
    asked = []
    monkeypatch.setattr(online, "_get", lambda url, limit: asked.append(url) or json.dumps(DOCS).encode())
    found = online.explore("  dune ")
    assert [b["title"] for b in found] == ["Dune", "Summary of Dune"]
    assert found[0]["rating"] == 4.3 and found[0]["rated"] == 200 and "Sci-fi" in found[0]["themes"] and "words" not in found[0] and found[1]["rating"] is None
    assert len(asked) == 1 and asked[0].startswith("https://openlibrary.org/search.json?q=dune")
    with pytest.raises(QuireError):
        online.explore("  ")


def test_what_books_are_about_comes_in_one_question(monkeypatch):
    asked = []

    def get(url, limit):
        asked.append(url)
        return json.dumps({"status": "ok", "result": {"/works/OL1W": {"description": {"value": "A *desert* [planet](https://x.org).\n\n----------\nAlso in: ..."}}, "/works/OL2W": {}}}).encode()
    monkeypatch.setattr(online, "_get", get)
    assert online.details(["/works/OL1W", "/works/OL2W", "/works/../x", "https://example.org/works/OL1W"]) == {"/works/OL1W": "A desert planet.", "/works/OL2W": ""}
    assert len(asked) == 1 and "example" not in asked[0]
    assert online.details(["bad"]) == {} and len(asked) == 1


def test_a_quick_search_asks_for_less_and_a_search_is_kept(service, monkeypatch):
    asked = []

    def get(url, limit):
        asked.append(url)
        return json.dumps({"docs": [{"key": "/works/OL1W", "title": "Dune", "author_name": ["Frank Herbert"], "ratings_count_5": 3, "ratings_count_1": 1,
                                     "first_sentence": ["Im Anfang war der Sand und nichts.", "In the week before their departure it was all a rush."]}]}).encode()
    monkeypatch.setattr(online, "_get", get)
    book, = service.explore("Dune", quick=True)
    assert book["stars"] == [3, 0, 0, 0, 1] and book["first"].startswith("In the week") and "editions" not in asked[0]
    service.explore(" dune ")
    assert "editions" in asked[1]
    service.explore("dune", quick=True), service.explore("dune")
    assert len(asked) == 2


def test_a_book_in_the_library_gets_what_readers_gave_it(service, tmp_path, monkeypatch):
    lib = service.lib
    a = lib.add_file(epub(tmp_path / "a.epub", title="Emma: A Novel", author="Jane Austen"))["book"]
    asked, docs = [], [{"key": "/works/OL9W", "title": "Emma", "author_name": ["Somebody Else"]},
                       {"key": "/works/OL1W", "title": "Emma", "author_name": ["Austen, Jane"], "ratings_average": 4.1, "ratings_count": 90, "first_publish_year": 1815, "number_of_pages_median": 474}]

    def get(url, limit):
        if "get_many" in url:
            return json.dumps({"result": {"/works/OL1W": {"description": "A matchmaker is wrong."}}}).encode()
        if "openlibrary" in url:
            asked.append(url)
        return json.dumps({"docs": docs}).encode()
    monkeypatch.setattr(online, "_get", get)
    before = lib.book(a)
    got = service.readers(a)
    assert (got["key"], got["rating"], got["rated"], got["year"], got["pages"]) == ("/works/OL1W", 4.1, 90, 1815, 474)
    assert got["about"] == "A matchmaker is wrong." and "title=Emma&author=Jane" in asked[0]
    assert service.readers(a) == got and len(asked) == 1 and lib.book(a) == before
    lib.update(a, {"title": "Persuasion"})  # it was another book after all
    assert service.readers(a) == {} == service.readers(a) and len(asked) == 2


@pytest.mark.parametrize("title, theirs, same", [
    ("Designing Your Life", "Design your life", True), ("Designing Your Life", "Designing Your Work Life", False),
    ("Co-Intelligence: Living and Working with AI", "Co-Intelligence", True), ("Emma", "Emma Brown", False)])
def test_a_title_may_be_written_a_little_differently(monkeypatch, title, theirs, same):
    monkeypatch.setattr(online, "_get", lambda url, limit: json.dumps({"docs": [{"key": "/works/OL1W", "title": theirs, "author_name": ["Bill Burnett"]}]}).encode())
    assert bool(online.readers(title, ["Bill Burnett"])) == same


def test_another_source_describes_a_book_open_library_says_nothing_of(service, tmp_path, monkeypatch):
    long, asked, down = "A girl walks through her mirror into a castle. " * 4, [], set()
    shop = [{"trackName": "Summary of Lonely Castle in the Mirror", "artistName": "Quick Reads", "description": long},
            {"trackName": "Lonely Castle in the Mirror", "artistName": "Somebody Else", "description": long}]
    pages = {"1": {"title": "Mizuki Tsujimura", "description": "Japanese writer", "extract": long},
             "2": {"title": "Lonely Castle in the Mirror", "description": "Japanese novel", "extract": "By Mizuki Tsujimura. " + long}}

    def get(url, limit):
        site = url.split("/")[2]
        asked.append(site)
        if site in down:
            raise OSError
        return json.dumps({"docs": [], "results": shop, "query": {"pages": pages}}).encode()
    monkeypatch.setattr(online, "_get", get)
    book = service.lib.add_file(epub(tmp_path / "a.epub", title="Lonely Castle in the Mirror", author="Mizuki Tsujimura"))["book"]
    service.lib.update(book, {"description": ""})
    down.add("en.wikipedia.org")
    assert service.readers(book) == {}  # nothing is remembered of a site that was down
    down.clear()
    got = service.readers(book)
    assert got["source"] == "Wikipedia" and got["about"].startswith("By Mizuki")
    seen = len(asked)
    assert service.readers(book) == got and len(asked) == seen
    shop.append({"trackName": "Lonely Castle in the Mirror: A Novel", "artistName": "Mizuki Tsujimura & Philip Gabriel", "description": long})
    assert online.blurb("Lonely Castle in the Mirror", ["Mizuki Tsujimura"]) == (long.strip(), "Apple Books")
    assert online.blurb("Lonely Castle in the Mirror", []) == ("", "")


def test_an_unreachable_site_says_so(monkeypatch):
    def down(url, limit):
        raise OSError
    monkeypatch.setattr(online, "_get", down)
    with pytest.raises(QuireError, match="couldn't be reached"):
        online.explore("dune")


@pytest.mark.parametrize("about, left", [
    ("<b>Uploaded by [StormRG]</b>", ""),
    ("Downloaded from z-lib.org", ""),
    ("<p>A good story.</p><p>Uploaded by someone</p>", "<p>A good story.</p><p></p>"),
    ("Uploaded by a stranger one night, the video changes everything for Mara, who has a week to find out who sent it.", None),
    ("Shared by three sisters, the house hides a secret.", None),
    ("<p>She scanned the crowd.</p>", None),
])
def test_credits_of_whoever_passed_a_file_on_are_left_out(about, left):
    assert without_credits(about) == (about if left is None else left)


def test_a_title_is_in_the_readers_language_when_there_is_one(monkeypatch):
    book = {"key": "/works/OL5W", "title": "O Alquimista", "author_name": ["Paulo Coelho"], "cover_i": 1,
            "editions": {"docs": [{"title": "The Alchemist: Deluxe Edition", "cover_i": 2, "language": ["eng"]}]}}
    monkeypatch.setattr(online, "_get", lambda url, limit: json.dumps({"docs": [book]}).encode())
    assert [(b["title"], b["cover"][-7:]) for b in online.explore("alchemist", "en")] == [("The Alchemist", "2-L.jpg")]
    assert online.explore("alquimista", "pt")[0]["title"] == "O Alquimista"


def test_recommendations_send_only_themes_and_leave_out_what_is_owned(service, tmp_path, monkeypatch):
    lib = service.lib
    a = lib.add_file(epub(tmp_path / "a.epub", title="Leading Well", author="Ann Lee"))["book"]
    lib.update(a, {"tags": ["Leadership"], "rating": 5})
    asked = []

    def doc(n, title, author, stars=4.0, **more):
        return {"key": f"/works/OL{n}W", "title": title, "author_name": [author], "cover_i": n, "ratings_average": stars, "ratings_count": 50, "subject": ["Leadership"]} | more

    def get(url, limit):
        asked.append(url)
        if "trending" in url:
            return json.dumps({"works": [{"key": "/works/OL7W"}, {"key": "/works/OL2W"}, {"key": "bad"}]}).encode()
        if "key%3A" in url:
            return json.dumps({"docs": [doc(2, "Start", "Bo Ray"), doc(7, "Habits", "Jo Cy")]}).encode()
        return json.dumps({"docs": [doc(1, "Leading Well", "Ann Lee"), doc(2, "Start", "Bo Ray"), doc(3, "Start Again", "Bo Ray"), doc(4, "Bare", "No Pic", cover_i=None),
                                    doc(5, "Hyped", "Mo Fan", 5.0, ratings_count=5), doc(6, "Proven", "Al Old", 4.4, ratings_count=400)]}).encode()
    monkeypatch.setattr(online, "_get", get)
    got = service.recommended()
    assert got["themes"] == ("Leadership",)
    assert [b["title"] for b in got["picked"]] == ["Proven", "Start", "Hyped"]  # five stars from five people count for less
    assert [b["title"] for b in got["popular"]] == ["Habits"]
    assert not any("Leading" in u or "Ann" in u for u in asked)
    before = len(asked)
    service.recommended()
    assert len(asked) == before  # once a day


def test_recommendations_that_failed_are_asked_for_again(service, monkeypatch):
    def down(url, limit):
        raise OSError
    monkeypatch.setattr(online, "_get", down)
    with pytest.raises(QuireError):
        service.recommended()
    monkeypatch.setattr(online, "_get", lambda url, limit: b"{}")
    assert service.recommended() == {"themes": (), "picked": [], "popular": []}


def test_a_shuffled_theme_leaves_out_what_is_owned_and_is_asked_for_once(service, tmp_path, monkeypatch):
    service.lib.add_file(epub(tmp_path / "a.epub", title="Known", author="Ann Lee"))
    asked = []

    def get(url, limit):
        asked.append(url)
        return json.dumps({"docs": [{"key": f"/works/OL{n}W", "title": title, "author_name": ["Ann Lee"], "cover_i": n, "ratings_average": 4, "ratings_count": 9}
                                    for n, title in ((1, "Known"), (2, "Unknown"))]}).encode()
    monkeypatch.setattr(online, "_get", get)
    assert [b["title"] for b in service.themed("Food")] == ["Unknown"] == [b["title"] for b in service.themed("Food")]
    assert len(asked) == 1 and "cooking" in asked[0]
    with pytest.raises(QuireError):
        service.themed("Nonsense")


def test_a_cover_comes_by_way_of_quire_only_for_its_own_page(service, monkeypatch):
    asked = []
    monkeypatch.setattr(online, "fetch_cover", lambda url: asked.append(url) or (b"\xff\xd8picture" if "/5-" in url else b"<html>"))
    from quire.server import create_app
    page = create_app(service, "secret").test_client()
    page.get("/?t=secret")
    assert page.get("/api/explore/cover/5").status_code == 403 and not asked  # as an address inside a book would ask
    mine = {"X-Quire": "1"}
    good = page.get("/api/explore/cover/5", headers=mine)
    assert good.data == b"\xff\xd8picture" and good.mimetype == "image/jpeg" and asked == ["https://covers.openlibrary.org/b/id/5-L.jpg"]
    assert page.get("/api/explore/cover/6", headers=mine).status_code == 400
    assert page.get("/api/explore/cover/..%2F5", headers=mine).status_code == 404


def test_answers_are_kept_between_starts_and_old_ones_are_given_at_once(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(online, "_get", lambda url, limit: asked.append(url) or json.dumps(DOCS).encode())

    def start():
        lib = Library(tmp_path / "lib")
        return lib, Service(lib, devices=DeviceManager(lambda: [], mtp=False, drives=False))
    lib, s = start()
    first = s.explore("dune")
    s.close()
    lib.close()
    lib, s = start()
    assert s.explore("Dune ") == first and len(asked) == 1
    s.found._db.execute("UPDATE answers SET at=at-90*86400/2")  # weeks later
    again = []
    monkeypatch.setattr(s.errands, "add", lambda name, work, urgency=5: again.append(work))
    assert s.explore("dune") == first and len(asked) == 1 and len(again) == 1
    again[0]()
    assert len(asked) == 2 and s.explore("dune") == first and len(again) == 1
    s.close()
    lib.close()


def test_filters_work_on_what_is_known_and_on_what_is_asked(service, monkeypatch):
    def doc(n, title, **more):
        return {"key": f"/works/OL{n}W", "title": title, "author_name": ["Ann Lee"], "cover_i": n, "ratings_average": 4, "ratings_count": 50, "number_of_pages_median": 200, "first_publish_year": 2010} | more
    asked = []

    def get(url, limit):
        asked.append(url)
        return json.dumps({"docs": [doc(1, "Short", number_of_pages_median=90), doc(2, "Loved", ratings_average=4.8), doc(3, "Disliked", ratings_average=2), doc(4, "Unmeasured", number_of_pages_median=None),
                                    doc(5, "Old", first_publish_year=1950), doc(6, "Dragons", subject=["Fantasy fiction"])]}).encode()
    monkeypatch.setattr(online, "_get", get)
    names = lambda books: [b["title"] for b in books]  # noqa: E731
    assert names(service.browse("", {"shortest": 100, "stars": 4})) == ["Loved", "Old", "Dragons"]  # a book of unknown length isn't one
    assert "number_of_pages_median%3A%5B100+TO" in asked[0] and "ratings_average" not in asked[0].split("&")[0]
    service.browse("", {"shortest": 100, "stars": 4})
    service.themed("Food")
    assert len(asked) == 2
    assert names(service.known("", {"until": 1999})) == ["Old"] and names(service.known("", {"kind": "fiction"})) == ["Dragons"] == names(service.known("", {"theme": "Fantasy"}))
    assert names(service.known("lov", {})) == ["Loved"] and names(service.known("oved", {})) == [] and names(service.known("ann drag", {})) == ["Dragons"]
    assert names(service.known("", {"order": "rating"}))[0] == "Loved" and len(asked) == 2


def test_a_picture_on_the_page_never_fetches_a_cover(service, monkeypatch):
    asked = []
    monkeypatch.setattr(online, "fetch_cover", lambda url: asked.append(url) or b"\xff\xd8picture")
    from quire.server import create_app
    page = create_app(service, "secret").test_client()
    page.get("/?t=secret")
    assert page.get("/covers/5-L.jpg").status_code == 404 == page.get("/covers/5-X.jpg").status_code and not asked
    page.get("/api/explore/cover/5", headers={"X-Quire": "1"}).close()
    with page.get("/covers/5-L.jpg") as r:
        assert r.data == b"\xff\xd8picture" and len(asked) == 1


def test_the_guide_has_its_covers_before_it_opens(service, monkeypatch):
    from io import BytesIO

    from PIL import Image

    from quire import classics
    page = BytesIO()
    Image.new("RGB", (900, 1400), "red").save(page, "JPEG")
    asked, broken = [], classics.BOOKS[3][2]

    def get(url, limit):
        asked.append(url)
        return b"not a picture" if f"/{broken}-" in url else page.getvalue()
    monkeypatch.setattr(online, "_get", get)
    assert not any(b["here"] for b in classics.books())
    classics.fetch(20)
    assert [b["key"] for b in classics.books() if not b["here"]] == [f"known-{broken}"] and len(asked) == len(classics.BOOKS)
    classics.fetch(20)
    assert len(asked) == len(classics.BOOKS) + 1  # only the one that is missing
    web = create_app(service, token="t").test_client()
    web.set_cookie("quire_session", "t")
    assert web.get(f"/covers/welcome/{classics.BOOKS[0][2]}.jpg").data[:2] == b"\xff\xd8" and web.get(f"/covers/welcome/{broken}.jpg").status_code == 404
    assert len(web.get("/api/welcome", headers={"X-Quire": "1"}).json["books"]) == len(classics.BOOKS)


def test_an_authors_books_are_only_theirs(service, monkeypatch):
    asked = []

    def get(url, limit):
        asked.append(urllib.parse.parse_qs(url.split("?")[1])["q"][0])
        docs = [{"key": "/works/OL1W", "title": "Own Your Future", "author_name": ["Paul B. Brown"], "cover_i": 5},
                {"key": "/works/OL2W", "title": "Paul Clifford", "author_name": ["Edward Bulwer Lytton"], "cover_i": 6, "subject": ["Brown, Paul B."]}]
        return json.dumps({"docs": [] if "Nobody" in url or "nobody" in url and "author" in url else docs}).encode()
    monkeypatch.setattr(online, "_get", get)
    titles = lambda books: [b["title"] for b in books]  # noqa: E731
    assert titles(service.explore("Paul B. Brown", by=True)) == ["Own Your Future"] and asked == ['author:("paul b brown" OR "paul b. brown")']
    assert titles(service.browse("Brown, Paul B.", {"order": "read"}, by=True)) == ["Own Your Future"] and asked[1].startswith('author:("paul b brown" OR ')
    assert titles(service.known("Paul B. Brown", {}, by=True)) == ["Own Your Future"]
    assert len(service.explore("Paul B. Brown")) == 2  # an ordinary search is kept apart
    assert online.wrote("J. K. Rowling", ["J.K. Rowling"]) and not online.wrote("Dan Brown", ["Dan Olsen", "Paul Brown"]) and not online.wrote("", ["A"])
    assert online._by("J. R. R. Tolkien") == online._by("Tolkien, J.R.R.") == 'author:("J R R Tolkien" OR "J.R.R. Tolkien")'
    service.explore('nobody "x', by=True)
    assert asked[-2:] == ['author:("nobody x")', 'nobody "x']  # nothing under that name, so anything goes


def test_closing_waits(tmp_path, monkeypatch):
    """Closing a database while another thread reads it brings Python down."""
    for long in (False, True):
        lib = Library(tmp_path / f"{long:d}")
        s = Service(lib, devices=DeviceManager(lambda: [], mtp=False, drives=False))
        begun, over, wrong = threading.Event(), threading.Event(), []

        def look(s=s, lib=lib, begun=begun, over=over, wrong=wrong):
            begun.set()
            over.wait(10) if long else time.sleep(.1)  # the internet is slow
            try:
                lib.setting("looked")
            except Exception as e:
                wrong.append(e)
        monkeypatch.setattr(s, "_fetch_ahead", look)
        s.fetch_ahead()
        assert begun.wait(5)
        began = time.monotonic()
        assert s.close() is not long and time.monotonic() - began < 3
        assert bool(lib._connections) is long  # still open for the one that didn't stop
        over.set()
        s._looking.join(5)
        assert not wrong and not s._looking.is_alive()
        lib.close()


@pytest.mark.parametrize("asked", [("recommended", ["AI", "Classics"], "en"), ("browse", "sea", {"theme": "Classics"}, "en"), ("blurb", "Emma", ["Jane Austen"])],
                         ids=["recommendations", "filters", "descriptions"])
def test_an_old_answer_is_given_at_once_and_fetched_again(service, asked):
    service.found.put(["old"], *asked)
    fetched = []
    assert service._ask(lambda: fetched.append(1) or ["new"], 0, *asked) == ["old"]
    end = time.monotonic() + 5
    while service.found.get(*asked)[1] != ["new"]:
        assert time.monotonic() < end, "it was never fetched again"
        time.sleep(.01)
    assert fetched == [1]
