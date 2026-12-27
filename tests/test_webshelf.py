"""Following sites, and saving pages to read later. No website is asked anything."""
import io
import time

import pytest
from PIL import Image

from quire import articles, webshelf
from quire.library import Library
from quire.service import Service
from quire.util import QuireError

FEED = """<rss xmlns:media="http://search.yahoo.com/mrss/" xmlns:c="http://purl.org/rss/1.0/modules/content/"><channel><title>Slow Notes</title>
<item><title>The older one</title><link>https://slow.example/old</link><pubDate>Mon, 02 Nov 2026 08:00:00 +0000</pubDate><description>Short.</description></item>
<item><title>The newer &amp; better one</title><link>https://slow.example/new</link><pubDate>Tue, 03 Nov 2026 08:00:00 +0000</pubDate>
<c:encoded>&lt;img width="1" src="https://slow.example/pixel.gif"&gt;&lt;p&gt;Hello &lt;img src="/pic.png"&gt;&lt;/p&gt;</c:encoded></item></channel></rss>"""
TEXT = "".join(f"<p>{'A sentence about nothing much, to have something to read. ' * 12}</p>" for _ in range(6))


def picture():
    out = io.BytesIO()
    Image.new("RGB", (1200, 800), "#884422").save(out, "PNG")
    return out.getvalue()


@pytest.fixture
def web(monkeypatch):
    """What the pretended internet answers, and what it was asked for."""
    pages = {"https://slow.example": '<html><head><link rel="alternate" type="application/rss+xml" href="/feed"></head></html>', "https://slow.example/feed": FEED,
             "https://slow.example/pic.png": picture(), "https://slow.example/old": f'<html><head><title>The older one</title><meta property="og:image" content="/pic.png"></head><body><article><h1>The older one</h1>{TEXT}</article></body></html>'}
    asked = []

    def get(self, url, limit, timeout=25):
        asked.append(url)
        if url not in pages:
            raise QuireError("That page couldn't be found.")
        data = pages[url]
        return (data if isinstance(data, bytes) else data.encode()), "text/html", "utf-8", url
    monkeypatch.setattr(articles.Page, "get", get)
    get.pages, get.asked = pages, asked
    return get


@pytest.fixture
def service(tmp_path):
    s = Service(Library(tmp_path / "lib"))
    yield s
    s.close()


def until(ready):
    for _ in range(200):
        if found := ready():
            return found
        time.sleep(.02)
    raise AssertionError("nothing happened")


def test_a_site_is_followed_by_the_address_of_any_page(service, web):
    assert service.web.follow("https://slow.example")["name"] == "Slow Notes"
    d = service.web.following()
    assert [p["title"] for p in d["posts"]] == ["The newer & better one", "The older one"]
    with pytest.raises(QuireError, match="already follow"):
        service.web.follow("https://slow.example")
    service.web.unfollow(d["sites"][0]["id"])
    assert service.web.following()["posts"] == []


def test_a_site_without_a_feed(service, web):
    web.pages["https://none.example"] = "<html></html>"
    with pytest.raises(QuireError, match="doesn't publish a feed"):
        service.web.follow("https://none.example")


def test_every_site_gets_colours_of_its_own(service, web):
    for n in range(3):
        web.pages[f"https://s{n}.example/feed"] = FEED
        service.web.follow(f"https://s{n}.example/feed")
    assert [s["look"] for s in service.web.following()["sites"]] == [0, 1, 2]


def test_pictures_come_from_the_post_or_from_its_page(service, web):
    service.web.follow("https://slow.example")
    posts = until(lambda: (d := service.web.following())["pictures"] == 0 and all(p["art"] for p in d["posts"]) and d["posts"])
    assert "https://slow.example/pixel.gif" not in web.asked
    with Image.open(service.web.art(posts[0]["key"])) as im:
        assert max(im.size) == 900
    before = len(web.asked)
    service.web.following()
    assert len(web.asked) == before  # kept
    assert service.web.art("../../library") is None and service.web.art("0" * 20) is None


def test_a_post_without_a_picture_is_asked_for_once(service, web):
    web.pages["https://slow.example/feed"] = FEED.replace('src="/pic.png"', 'src="/gone.png"')
    service.web.follow("https://slow.example")
    until(lambda: service.web.following()["pictures"] == 0)
    assert not service.web.following()["posts"][0]["art"] and web.asked.count("https://slow.example/gone.png") == 1


@pytest.mark.parametrize("item, found", [
    ('<media:thumbnail url="/a.jpg"/>', "https://x.example/a.jpg"), ('<enclosure type="audio/mpeg" url="/a.mp3"/>', ""), ('<enclosure type="image/png" url="/b.png"/>', "https://x.example/b.png"),
    ('<description>&lt;img src="https://x.example/c.jpg?a=1&amp;amp;b=2"&gt;</description>', "https://x.example/c.jpg?a=1&b=2")])
def test_which_picture(item, found):
    feed = f'<rss xmlns:media="http://search.yahoo.com/mrss/"><channel><title>X</title><item><title>T</title><link>https://x.example/t</link>{item}</item></channel></rss>'
    assert webshelf.parse(feed.encode(), "https://x.example/feed")[1][0]["picture"] == found


def test_a_post_becomes_a_book_and_can_wait(service, web):
    service.web.follow("https://slow.example")
    job = service.add_links("https://slow.example/old", later=True)
    until(lambda: job.view()["state"] not in ("waiting", "running"))
    kept = service.web.later()
    assert [b["title"] for b in kept["books"]] == ["The older one"] and kept["books"][0]["from"] == "slow.example"
    post = service.web.following()["posts"][1]
    assert post["book"] == kept["books"][0]["id"] and post["kept"] and post["sent"] is False
    service.lib.set_aboard("k", "Kindle", "kindle", [post["book"]])
    assert service.web.following()["posts"][1]["sent"] is True


def test_the_list_for_saved_pages_stays(service):
    """Quire looks for it by its name, and it has a place of its own in the reading list."""
    ident = service.web.list_id()
    with pytest.raises(QuireError, match="always there"):
        service.lib.save_list(ident, "Something else")
    with pytest.raises(QuireError, match="always there"):
        service.lib.delete_list(ident)
    mine = service.lib.save_list(None, "Summer")
    service.lib.save_list(mine, "Winter")
    service.lib.delete_list(mine)
    assert [x["name"] for x in service.lib.lists()] == [webshelf.LATER]
