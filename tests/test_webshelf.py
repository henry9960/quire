"""Following sites, and saving pages to read later. No website is asked anything."""
import io
import time

import pytest
from PIL import Image

from quire import articles, postlist, webshelf
from quire.images import on_a_card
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
    with pytest.raises(QuireError, match="couldn't find a feed or a list of posts"):
        service.web.follow("https://none.example")


def test_a_profile_on_substack_leads_to_its_newsletter(service, web):
    who = "https://substack.com/api/v1/user/{}/public_profile"
    web.pages |= {who.format("ada"): '{"name": "Ada", "primaryPublication": {"subdomain": "slow-notes"}}', who.format("reader"): '{"name": "R", "primaryPublication": null}', who.format("odd"): '{"primaryPublication": {"subdomain": "evil.example/x?"}}',
                  "https://slow-notes.substack.com/feed": FEED, "https://slow-notes.substack.com/": "<html></html>", "https://substack.com/": CARDS}
    assert service.web.follow("https://substack.com/@ada")["name"] == "Slow Notes"
    assert service.web._sites()[0]["feed"] == "https://slow-notes.substack.com/feed"
    for path in ("@reader", "@odd"):
        with pytest.raises(QuireError, match="couldn't find a newsletter"):
            service.web.follow(f"https://substack.com/{path}")
    with pytest.raises(QuireError, match="Substack's own"):
        service.web.follow("https://substack.com/")
    assert len(service.web._sites()) == 1


def test_a_site_can_be_called_something_else(service, web):
    ident = service.web.follow("https://slow.example")["id"]
    assert service.web.rename(ident, "  Ada's \n notes ")["name"] == "Ada's notes"
    service.web.check()
    site = service.web.following()["sites"][0]
    assert (site["name"], site["own"]) == ("Ada's notes", "Slow Notes")  # looking for new posts leaves it alone
    with pytest.raises(QuireError, match="already follow Ada's notes"):
        service.web.follow("https://slow.example")
    assert len(service.web.rename(ident, "x" * 200)["name"]) == 80
    assert service.web.rename(ident, " ")["name"] == "Slow Notes"
    with pytest.raises(QuireError, match="don't follow"):
        service.web.rename("gone", "Name")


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


CARDS = """<html><head><title>Home</title><link rel="icon" href="/favicon.png"></head><body><nav><a href="/posts">Posts</a><a href="/about">About</a></nav><main><h2>Latest posts</h2>
<article><h3><a href="/posts/two/">The second &amp; longer one</a></h3><p>March 31, 2026 \u00b7 by Ada Quill</p><p>What the second one is about, in a sentence of some length.</p><a href="/tags/c">c</a><a href="/tags/d">d</a></article>
<article><h3><a href="/posts/one/">The first one</a></h3><p>December 10, 2025</p><a href="/tags/c">c</a></article></main><footer><a href="/imprint-of-this">Imprint</a></footer></body></html>"""


def test_a_site_without_a_feed_is_followed_by_its_page(service, web):
    web.pages |= {"https://plain.example": CARDS, "https://plain.example/posts/two/": "<html><head><link rel='icon' href='/favicon.png'></head><body><p>Hello</p></body></html>", "https://plain.example/favicon.png": picture()}
    assert service.web.follow("https://plain.example")["name"] == "plain.example"
    posts = until(lambda: (d := service.web.following())["pictures"] == 0 and d["posts"])
    assert [(p["title"], p["date"][:10], p["url"]) for p in posts] == [("The second & longer one", "2026-03-31", "https://plain.example/posts/two/"), ("The first one", "2025-12-10", "https://plain.example/posts/one/")]
    assert posts[0]["about"].startswith("What the second") and posts[0]["art"]  # the site's icon, as it has no picture
    service.web.seen([p["url"] for p in posts])
    web.pages["https://plain.example"] = CARDS.replace("<article>", '<article><h3><a href="/posts/three/">A third</a></h3><p>April 2, 2026</p></article><article>', 1)
    service.web.check()
    assert [(p["title"], p["new"]) for p in service.web.following()["posts"]] == [("A third", True), ("The second & longer one", False), ("The first one", False)]
    web.pages["https://plain.example"] = "<html><body>Back soon</body></html>"
    service.web.check()
    d = service.web.following()
    assert len(d["posts"]) == 3 and "couldn't be read" in d["sites"][0]["problem"]


def test_the_page_with_all_posts_is_followed_rather_than_the_first_page(service, web):
    web.pages |= {"https://plain.example": CARDS, "https://plain.example/posts": CARDS.replace("<h2>Latest posts</h2>", ""), "https://plain.example/posts/two/": "<html><body><a href='/posts'>All</a></body></html>", "https://plain.example/": CARDS}
    service.web.follow("https://plain.example/posts/two/")
    assert service.web._sites()[0]["feed"] == "https://plain.example/posts" and service.web._sites()[0]["name"] == "plain.example"
    with pytest.raises(QuireError, match="already follow"):
        service.web.follow("https://plain.example")


def listed(body, at="https://x.example/"):
    return [(p["title"], p["date"][:10]) for p in postlist.posts_in(postlist.page_of(f"<html><body>{body}</body></html>".encode()), at)]


def test_ways_to_list_posts():
    assert listed("<h2>2026</h2><ul><li>Mar 3 <a href='/a'>Alpha</a></li><li>Feb 1 <a href='/b'>Beta</a></li></ul><h2>2025</h2><ul><li>9 Dec <a href='/c'>Gamma</a></li></ul>") == [("Alpha", "2026-03-03"), ("Beta", "2026-02-01"), ("Gamma", "2025-12-09")]
    assert listed("<p><a href='/2026/02/12/alpha/'>Alpha</a></p><p><a href='/2024/01/05/beta/'>Beta</a></p>") == [("Alpha", "2026-02-12"), ("Beta", "2024-01-05")]
    assert listed("<table><tr><td><time datetime='2026-01-02'>2 Jan</time></td><td><a href='/a'>Alpha</a></td></tr><tr><td><time datetime='2026-01-01'>1 Jan</time></td><td><a href='/b'>Beta</a></td></tr></table>") == [("Alpha", "2026-01-02"), ("Beta", "2026-01-01")]
    assert listed("<ul>" + "".join(f"<li><a href='/essays/{n}'>Essay {n}</a></li>" for n in "abc") + "</ul>") == [("Essay a", ""), ("Essay b", ""), ("Essay c", "")]
    assert listed("<p>Words about <a href='/a'>one thing</a> and, at rather greater length than that, about <a href='/b'>another thing</a> and <a href='/c'>a third</a>, which is how a text goes on.</p>") == []
    assert listed("<a href='https://elsewhere.example/a'>A</a><a href='/tags/b'>B</a><a href='javascript:x()'>C</a>") == []


def test_a_shop_is_not_a_blog(service, web):
    web.pages["https://shop.example"] = "<html><body>" + "".join(f"<div><h2><a href='/thing-{n}'>Thing {n}</a></h2></div>" for n in range(8)) + "</body></html>"
    with pytest.raises(QuireError, match="couldn't find a feed"):
        service.web.follow("https://shop.example")


def test_an_icon_becomes_a_picture():
    for size, colour in ((16, "#000"), (32, "#884422"), (512, "#ffffff")):
        out = io.BytesIO()
        Image.new("RGBA", (size, size), colour).save(out, "PNG")
        with Image.open(io.BytesIO(on_a_card(out.getvalue()))) as im:
            assert im.size == (900, 720)
    assert on_a_card(b"<svg/>") is None
