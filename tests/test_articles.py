"""Web pages turned into books. No page is fetched here: `web` stands in for the internet."""
import gzip
import io
import json
import socket
import threading
import time
import zipfile
import zlib

import pytest
from bench import Bench, story
from lxml import etree
from PIL import Image

from quire import articles, sources
from quire.library import Library
from quire.util import QuireError

CHECK = sources.Web.allow  # conftest replaces it, and these addresses need no internet to be judged
LONG = "The harbour lights came on one by one while the ferry turned, and nobody on the quay said a word about it until morning. "


def page(body, head="", title="The Quay at Night | Harbour Notes", lang="en"):
    return f'<!DOCTYPE html><html lang="{lang}"><head><meta charset="utf-8"><title>{title}</title>{head}</head><body>{body}</body></html>'.encode()


def words(blocks):
    return [" ".join("".join(b.itertext()).split()) for b in blocks]


def photo(w=800, h=400):
    out = io.BytesIO()
    Image.new("RGB", (w, h), "teal").save(out, "PNG")
    return out.getvalue()


@pytest.fixture
def web(monkeypatch):
    """{address: bytes, or (bytes, kind, charset)}. Anything else can't be reached."""
    there, asked = {}, []

    def get(self, url, limit, timeout=25):
        asked.append(url)
        if url not in there:
            raise QuireError(f"{self.name} couldn't be reached.")
        found = there[url]
        return (*found, url) if isinstance(found, tuple) else (found, "text/html", "utf-8", url)
    monkeypatch.setattr(articles.Page, "get", get)
    there["asked"] = asked
    return there


def test_links_in_what_was_pasted():
    found = articles.links_in("Look: https://www.a.com/x/?utm_source=mail&id=2#top, a.com/x?id=2 and (http://b.org/caf\u00e9) or e.g. nothing.else")
    assert found[:2] == ["https://www.a.com/x/?id=2", "http://b.org/caf%C3%A9"]
    assert articles.links_in("no links here, only words. file:///C:/x javascript:alert(1)") == []


def test_facts_given_to_search_engines():
    facts = {"@graph": [{"@type": "Person", "@id": "#me", "name": "Ada Quill"}, {"@type": "BlogPosting", "headline": "The Quay at Night", "author": {"@id": "#me"},
             "datePublished": "2024-03-09T08:00:00Z", "keywords": ["Sea", "Night"], "isAccessibleForFree": False}]}
    a = articles.read(page(f"<article><h1>The Quay at Night</h1><p>{LONG * 3}</p></article>", f'<script type="application/ld+json">{json.dumps(facts)}</script>'),
                      "https://www.harbour.example/quay")
    assert (a.title, a.authors, a.site, a.date, a.tags, a.language, a.part) == ("The Quay at Night", ["Ada Quill"], "Harbour Notes", "2024-03-09", ["Sea", "Night"], "en", True)


def test_a_page_that_only_says_it_in_words():
    a = articles.read(page(f"<header><h1>The Quay at Night</h1><span>26 Nov 2026</span></header><article><p>What the lights meant. 11 min read.</p><p>{LONG * 3}</p></article>",
                           '<meta name="description" content="What the lights meant. By Ada Quill.">'), "https://harbour.example/quay")
    assert (a.authors, a.date) == (["Ada Quill"], "2026-11-26")
    assert words(a.blocks) == [LONG.strip() + (" " + LONG.strip()) * 2]


def test_menus_comments_and_hidden_things_stay_out():
    body = (f'<nav><p>{LONG}</p></nav><div class="siteSidebar sidebar"><p>{LONG}</p></div><main><article><h1>The Quay at Night</h1><p>One. {LONG * 3}</p>'
            f'<div class="share-buttons">Share this</div><p style="display:none">Secret {LONG}</p><p>Two. {LONG * 3}</p><footer>\u00a9 us</footer></article>'
            f'<section id="comments">{"".join(f"<p>Comment {n} {LONG}</p>" for n in range(90))}</section></main>')
    a = articles.read(page(body), "https://harbour.example/quay")
    assert [w[:4] for w in words(a.blocks)] == ["One.", "Two."]


def test_old_pages_with_breaks_and_tables():
    body = f"<table><tr><td>menu</td><td><font>July 2023<br><br>One. {LONG * 3}<br><br>Two. <i>{LONG}</i>{LONG}<br>same</font></td></tr></table>"
    a = articles.read(page(body, title="How to Row"), "http://old.example/row.html")
    assert (a.title, a.date, a.authors) == ("How to Row", "2023-07", ["old.example"])
    assert [w[:4] for w in words(a.blocks)][-2:] == ["One.", "Two."] and a.blocks[-1].find("br") is not None


def test_what_is_kept_of_the_layout():
    body = (f'<article><h1>The Quay at Night</h1><p>{LONG * 3}<a href="/more">more</a></p><h2 id="b">Boats</h2><ul><li>One</li><li><p>Two</p><p>and a half</p></li></ul>'
            '<div class="wr-note"><span>handwritten</span></div><pre>a\n  b</pre><blockquote><p>Said</p></blockquote>'
            '<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table><p onclick="x()">See <a href="#b">boats</a><a href="javascript:x()">no</a></p></article>')
    a = articles.read(page(body), "https://harbour.example/quay")
    assert [b.tag for b in a.blocks] == ["p", "h2", "ul", "p", "pre", "blockquote", "table", "p"]
    assert a.blocks[0].find("a").get("href") == "https://harbour.example/more"
    assert a.blocks[3].get("class") == "aside" and a.blocks[4].text == "a\n  b"
    assert [x.get("href") for x in a.blocks[-1].iter("a")] == ["#b", None] and not a.blocks[-1].attrib


def test_strict_pages_and_odd_letters():
    strict = f'<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml" xml:lang="fr"><head><title>\u00c9t\u00e9</title></head><body><p>{LONG * 3}</p></body></html>'.encode()
    a = articles.read(strict, "https://x.example/ete")
    assert (a.title, a.language, len(a.blocks)) == ("\u00c9t\u00e9", "fr", 1)
    old = '<html><head><meta http-equiv="Content-Type" content="text/html; charset=windows-1251"><title>\u041c\u043e\u0440\u0435</title></head><body></body></html>'
    assert articles.read(articles.decoded(old.encode("cp1251"), "windows-1251"), "https://x.example/").title == "\u041c\u043e\u0440\u0435"


def test_nothing_on_the_persons_own_network(monkeypatch):
    monkeypatch.setattr(sources.Web, "allow", CHECK)
    for url in ("http://127.0.0.1/x", "http://192.168.1.1/", "http://[::1]/"):
        with pytest.raises(QuireError, match="own network"):
            articles.Page(url).allow(url)


@pytest.fixture
def bench(tmp_path):
    b = Bench(tmp_path)
    yield b
    b.s.close()


def test_a_pasted_link_becomes_an_essay(bench, web):
    web["https://harbour.example/quay"] = page(f'<article><h1>The Quay at Night</h1><img src="/a.png" alt="Lights"><p>{LONG * 4}</p><h2>Later</h2><p>{LONG * 2}</p><img src="/gone.png"></article>',
                                               '<meta property="og:image" content="/front.png"><meta name="author" content="Ada Quill">')
    web["https://harbour.example/a.png"] = web["https://harbour.example/front.png"] = photo()
    job = bench.s.add_links("https://harbour.example/quay?utm_source=x")
    bench.done()
    (r,) = job.view()["results"]
    assert (r["ok"], r["result"], r["where"], r["message"]) == (True, "added", "Essays", "1 picture couldn't be used")
    b = bench.lib.book(r["book"])
    assert (b["title"], b["authors"], b["publisher"], b["identifiers"]["url"]) == ("The Quay at Night", ["Ada Quill"], "Harbour Notes", "https://harbour.example/quay")
    assert b["cover"] and [c["name"] for c in bench.lib.categories() if c["count"]] == ["Essays"]
    with zipfile.ZipFile(bench.lib.file(b["id"], "epub")) as z:
        text = z.read("OEBPS/article.xhtml").decode()
        assert "image0000.png" in text and "gone" not in text and "Later" in z.read("OEBPS/nav.xhtml").decode()
    # The same page again, written another way, is not a second book.
    again = bench.s.add_links("http://www.harbour.example/quay/#later")
    bench.done()
    assert again.view()["results"][0]["result"] == "duplicate" and bench.lib.search()["total"] == 1
    assert bench.s.produce(b["id"], "azw3").stat().st_size > 1000


def test_into_the_category_on_show_and_one_bad_link(bench, web):
    web["https://a.example/one"] = page(f"<article><h1>One</h1><p>{LONG * 5}</p></article>", title="One")
    web["https://a.example/app"] = page('<div id="root"></div>')
    shelf = bench.lib.save_category(None, "Sea", "blue", None)
    job = bench.s.add_links("https://a.example/one\nhttps://a.example/app https://a.example/nowhere", shelf)
    bench.done()
    r = job.view()["results"]
    assert [x["ok"] for x in r] == [True, False, False] and r[0]["where"] == "Sea" and "couldn't find an article" in r[1]["message"]
    with pytest.raises(QuireError, match="Paste a link"):
        bench.s.add_links("hello")


def test_a_link_to_a_book(bench, web, tmp_path):
    from bench import story
    path = story(tmp_path / "b.epub", [("One", [LONG])])
    web["https://a.example/b.epub"] = (path.read_bytes(), "application/epub+zip", "")
    job = bench.s.add_links("https://a.example/b.epub")
    bench.done()
    assert job.view()["results"][0]["title"] == "The Lamp Room"


# -- what websites really do ----------------------------------------------------------------------
def body(*parts, title="The Quay at Night", **more):
    return page(f"<article><h1>{title}</h1>{''.join(parts)}</article>", title=title, **more)


P = f"<p>{LONG * 3}</p>"


def read(data, url="https://harbour.example/quay"):
    return articles.read(data, url)


def test_links_as_people_paste_them():
    links = articles.links_in
    assert links("See https://a.example/one. Also https://a.example/two, (https://a.example/Quay_(town)) and [this](https://a.example/three)!") == [
        "https://a.example/one", "https://a.example/two", "https://a.example/Quay_(town)", "https://a.example/three"]
    assert links("Look at main.py and README.md, then run it") == []
    assert links("a.example\nb.example") == ["https://a.example", "https://b.example"]
    assert links("http://a.example:99999/x https://[::1 https:///x http://\ud800.example/") == []


def test_an_odd_address_already_in_the_library_stops_nothing():
    for odd in ("http://a.example:port/", "http://[::1", "http:///x", "https://" + "a" * 80 + "\u00e9.example/"):
        assert articles.same_page(odd) == odd


@pytest.mark.parametrize("address", ["127.0.0.1", "10.1.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1", "::1", "::", "fe80::1%4", "fec0::1", "fc00::1",
                                     "::ffff:127.0.0.1", "::ffff:192.168.1.1", "64:ff9b::7f00:1", "64:ff9b::c0a8:101", "::127.0.0.1", "ff0e::1", "2002:7f00:1::"])
def test_addresses_that_are_not_out_on_the_internet(address):
    assert not articles._public(address)


def test_addresses_that_are():
    assert articles._public("93.184.216.34") and articles._public("2606:2800:220:1:248:1893:25c8:1946") and articles._public("64:ff9b::5db8:d822")


@pytest.fixture
def site(monkeypatch):
    """A website on this computer that says exactly what a test tells it to, and that Quire takes for one on the internet."""
    says, server = {}, socket.create_server(("127.0.0.1", 0))
    port = server.getsockname()[1]

    def serve():
        while True:
            try:
                one, _ = server.accept()
            except OSError:
                return
            threading.Thread(target=answer, args=(one,), daemon=True).start()

    def answer(one):
        with one:
            try:
                path = one.recv(65536).split(b" ")[1].decode()
                says.setdefault("asked", []).append(path)
                for part in says[path] if isinstance(says[path], (list, tuple)) else [says[path]]:
                    if isinstance(part, float):
                        time.sleep(part)
                    else:
                        one.sendall(part)
            except (OSError, KeyError, IndexError):
                pass
    threading.Thread(target=serve, daemon=True).start()
    real = articles._public
    monkeypatch.setattr(sources.Web, "allow", lambda self, url: None)
    for where in (articles, sources):
        monkeypatch.setattr(where, "_public", lambda a: a == "127.0.0.1" or real(a))
    for proxy in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(proxy, raising=False)
    monkeypatch.setattr("urllib.request.getproxies", dict)
    says["at"] = f"http://127.0.0.1:{port}"
    yield says
    server.close()


def answer(content, kind="text/html; charset=utf-8", length=None, more=""):
    head = f"HTTP/1.1 200 OK\r\nContent-Length: {len(content) if length is None else length}\r\n{f'Content-Type: {kind}' + chr(13) + chr(10) if kind else ''}{more}\r\n"
    return head.encode() + content


def ask(site, path, limit=1_000_000, timeout=5):
    return articles.Page(site["at"]).get(site["at"] + path, limit, timeout)


def test_an_answer_that_is_cut_short_is_not_taken_for_the_whole_page(site):
    site["/cut"] = answer(body(P), length=100_000)
    site["/chunks"] = b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\nff\r\nhalf"
    site["/odd"] = b"what is this\r\n\r\n"
    for path in ("/cut", "/chunks", "/odd"):
        with pytest.raises(QuireError, match="dropped|couldn't be reached"):  # Windows may say either
            ask(site, path)


def test_answers_without_end(site):
    site["/big"] = [answer(b"x" * 50_000, length=10 ** 12), *[b"x" * 50_000] * 40]
    with pytest.raises(QuireError, match="too large"):
        ask(site, "/big")
    site["/slow"] = [b"HTTP/1.1 200 OK\r\n", *[b"X: y\r\n", .05] * 200]
    began = time.monotonic()
    with pytest.raises(QuireError):
        ask(site, "/slow", timeout=.1)  # each wait is short enough, but all together they aren't
    assert time.monotonic() - began < 4


def test_compressed_answers(site):
    site["/zip"] = answer(gzip.compress(body(P)), more="Content-Encoding: gzip\r\n")
    assert b"harbour lights" in ask(site, "/zip")[0]
    packer = zlib.compressobj(9, zlib.DEFLATED, 31)
    bomb = b"".join(packer.compress(bytes(1_000_000)) for _ in range(50)) + packer.flush()
    site["/bomb"] = answer(bomb, more="Content-Encoding: gzip\r\n")
    with pytest.raises(QuireError, match="too large"):
        ask(site, "/bomb")
    site["/br"] = answer(b"\x00\x01", more="Content-Encoding: br\r\n")
    with pytest.raises(QuireError, match="can't read"):
        ask(site, "/br")


def test_a_page_that_does_not_say_what_it_is(site):
    site["/bare"] = answer(body(P), kind=None)
    assert ask(site, "/bare")[1] == "text/html"


def test_an_address_that_changes_its_answer(site, monkeypatch):
    """A name can lead somewhere public when it is checked, and to this computer when it is used."""
    for where in (articles, sources):
        monkeypatch.setattr(where, "_public", lambda a: False)
    site["/secret"] = answer(b"the router's settings")
    with pytest.raises(QuireError, match="own network"):
        ask(site, "/secret")
    assert "asked" not in site


def test_redirects_are_checked_too(site, monkeypatch):
    def allow(self, url):
        if "inside" in url:
            raise QuireError("That catalogue pointed at a private address, so Quire didn't follow it.")
    monkeypatch.setattr(sources.Web, "allow", allow)
    site["/go"] = f"HTTP/1.1 302 Found\r\nLocation: {site['at']}/inside\r\nContent-Length: 0\r\n\r\n".encode()
    site["/inside"] = answer(b"secret")
    with pytest.raises(QuireError, match="own network"):
        ask(site, "/go")
    assert site["asked"] == ["/go"]


def test_names_that_are_not_names(monkeypatch):
    monkeypatch.setattr(sources.Web, "allow", CHECK)
    with pytest.raises(QuireError, match="address Quire can open"):
        articles.Page("http://a..example/").allow("http://a..example/")


def test_what_a_website_calls_an_encoding():
    for name, real, words_ in (("Shift_JIS", "cp932", "\u2460\u9ad9\u6a4b"), ("gb2312", "gb18030", "\u9555\u56af"), ("ISO-8859-1", "cp1252", "\u201cquay\u201d")):
        old = f'<html><head><meta charset="{name}"><title>{words_}</title></head><body></body></html>'
        assert read(articles.decoded(old.encode(real), name)).title == words_
    # What came with the page counts for more than what the page says of itself.
    assert read(articles.decoded('<html><head><meta charset="iso-8859-1"><title>Caf\u00e9</title></head></html>'.encode(), "utf-8")).title == "Caf\u00e9"
    for odd in ("idna", "undefined", "hex", "no-such-thing"):
        assert articles.decoded(b"<p>x</p>", odd) == b"<p>x</p>"
    began = time.monotonic()
    articles.decoded(b"<meta " * 300_000, "iso-8859-1")
    assert time.monotonic() - began < 2


# -- facts -----------------------------------------------------------------------------------------
def ld(*things):
    return "".join(f'<script type="application/ld+json">{json.dumps(t)}</script>' for t in things)


def test_who_did_not_write_it():
    comment = f'<div class="comments"><div class="comment"><a rel="author" href="/u">Mo Carter</a><p>{LONG}</p></div></div>'
    aside = '<aside><a class="author-name">Ben Reed</a></aside><div class="related"><span class="byline">By Cy Marsh</span></div>'
    assert read(page(f"{aside}<article><h1>The Quay at Night</h1>{P}</article>{comment}")).authors == ["Harbour Notes"]
    for name in ("Admin", "admin", "editor", "Staff Writer", "@quill", "ada_quill92", "https://social.example/ada", "social.example/ada", "ada@harbour.example", "Unknown"):
        assert read(body(P, head=f'<meta name="author" content="{name}"><meta property="og:site_name" content="Harbour Notes">')).authors == ["Harbour Notes"], name
        assert read(body(P, head=ld({"@type": "Article", "author": {"@type": "Person", "name": name}}) + '<meta name="author" content="Ada Quill">')).authors == ["Ada Quill"]
    for said in ("A town destroyed by Hurricane Doris.", "How the harbour was run by Mad King George"):
        assert read(body(P, head=f'<meta name="description" content="{said}">')).authors == ["harbour.example"]
    assert read(body(f'<blockquote><p>{LONG}</p><span class="author">Mo Carter</span></blockquote>', P)).authors == ["harbour.example"]


def test_who_did():
    author = lambda head="", *parts: read(body(*parts, P, head=head)).authors  # noqa: E731
    assert author("", '<div class="byline">By <a rel="author">Ada Quill</a> on 3 May 2024</div>') == ["Ada Quill"]
    assert author("", '<p class="author">Ada Quill | 3 May 2024</p>') == ["Ada Quill"]
    assert author("", '<figure class="author_image"><span>Ada Quill\'s Picture</span></figure><h5 itemprop="author">Ada Quill</h5>') == ["Ada Quill"]
    assert author('<meta name="citation_author" content="Quill, Ada"><meta name="citation_author" content="Reed, Ben">') == ["Ada Quill", "Ben Reed"]
    assert author('<meta name="author" content="By Ada Quill and Ben Reed">') == ["Ada Quill", "Ben Reed"]
    assert author('<meta name="author" content="Ada Quill, Science Editor">') == ["Ada Quill"]
    assert author(ld({"@type": "Article", "author": {"@type": "Organization", "name": "Boats and Harbours"}})) == ["Boats and Harbours"]
    assert author(ld({"@type": "Article", "author": {"@type": "Person", "name": "Ada Quill"}}) + '<meta property="og:site_name" content="Ada Quill">',
                  '<p class="author">Mo Carter</p>') == ["Ada Quill"]
    a = read(page(f"<article><h1>The Quay at Night</h1>{P}</article>", title="The Quay at Night - by Ada Quill"))
    assert (a.title, a.authors, a.site) == ("The Quay at Night", ["Ada Quill"], "harbour.example")


def test_facts_about_another_page():
    other = {"@type": "NewsArticle", "headline": "Something Else", "url": "https://harbour.example/else", "author": {"name": "Mo Carter"}, "datePublished": "2020-01-01"}
    a = read(body(P, head=ld({"@type": "ItemList", "itemListElement": [other, other]})))
    assert (a.title, a.authors, a.date) == ("The Quay at Night", ["harbour.example"], "")
    ours = {"@type": "Article", "headline": "The Quay &amp; the Night", "mainEntityOfPage": {"@id": "https://www.harbour.example/quay/"}, "author": {"name": "Ada Quill"}}
    a = read(body(P, title="The Quay & the Night", head=ld(other, ours)))
    assert (a.title, a.authors) == ("The Quay & the Night", ["Ada Quill"])


def test_titles():
    def title(whole, heads="", head="", url="https://harbournotes.example/quay"):
        a = read(page(f"{heads}<article>{P}</article>", head, whole), url)
        return a.title, a.site
    assert title("Harbour Notes: The Quay at Night") == ("The Quay at Night", "Harbour Notes")
    assert title("The Quay at Night - Harbour Notes", "<h1>Harbour Notes</h1>") == ("The Quay at Night", "Harbour Notes")
    assert title("The Quay at Night | Sea Letters", '<h1><a href="/">Sea Letters</a></h1><h1>The Quay at Night</h1>') == ("The Quay at Night", "Sea Letters")
    assert title("The Quay at Night", "<h1>The Quay</h1>") == ("The Quay at Night", "harbournotes.example")
    assert title("The Quay \u2013 a story", "<h1>The Quay \u2013 a story</h1>", '<meta property="og:title" content="The Quay \u2013 a story">')[0] == "The Quay \u2013 a story"
    assert title("Ada Quill The Quay at Night", "<h1>The Quay at Night</h1>")[0] == "The Quay at Night"
    assert title("", "<h1>The Quay at Night</h1>")[0] == "The Quay at Night"


def test_the_date_of_something_else():
    date = lambda *parts, head="": read(page(f"<h1>The Quay at Night</h1>{''.join(parts)}{P}", head)).date  # noqa: E731
    assert date("<p>Updated 3 May 2024</p>") == date("<span>Last modified: May 3, 2024</span>") == ""
    assert date("<p>Join us on 3 May 2024 in Hull</p>") == date("<p>Sale ends 3 May 2024</p>") == date("<p>Marathon 12 2020</p>") == ""
    assert date("<aside><time datetime='2020-01-01'>1 Jan</time></aside>") == date(f"<p>{LONG} On <time datetime='1912-04-15'>that day</time> it sank. {LONG}</p>") == ""
    assert date("<time class='updated' datetime='2025-05-05'></time><time class='published' datetime='2024-05-03'></time>") == "2024-05-03"
    assert date("<p>3 May 2999</p>") == date(head='<meta name="date" content="2999-01-01">') == ""
    assert date("<p>Published on Friday, 3 May 2024 at 10:30 GMT</p>") == date("<b>By Ada Quill</b><p>By Ada Quill, May 3rd, 2024</p>") == "2024-05-03"
    assert date("<p>2024\u5e745\u67083\u65e5</p>") == "2024-05-03"
    assert date(head='<meta name="citation_publication_date" content="2017">') == "2017"
    assert [articles.spoken(d) for d in ("2017", "2017-03", "2017-03-09")] == ["2017", "March 2017", "9 March 2017"]


# -- the words -------------------------------------------------------------------------------------
def tags(a):
    return [b.tag for b in a.blocks]


def test_an_article_in_pieces():
    piece = lambda n: f'<div class="wrap"><div class="body-text"><p>Part {n}. {LONG * 3}</p></div></div>'  # noqa: E731
    a = read(page(f"<h1>The Quay at Night</h1><div>{piece(1)}<div>Buy a boat</div>{piece(2)}{piece(3)}</div>"))
    assert [w[:7] for w in words(a.blocks) if w.startswith("Part")] == ["Part 1.", "Part 2.", "Part 3."]
    # The first paragraph outside the box with the rest, and a long run of boxes inside each other.
    a = read(page(f'<div><p>First. {LONG}</p><div>{P * 12}</div></div>'))
    assert words(a.blocks)[0].startswith("First.")
    nested = "".join(f"<div>Level {n}. {LONG}" for n in range(60)) + "</div>" * 60
    assert len(read(page(nested)).blocks) == 60
    # And one of several whole articles.
    a = read(page("".join(f"<article><h2>{t}</h2><p>{t}. {LONG * 4}</p></article>" for t in ("Boats", "The Quay at Night", "Ropes")), title="The Quay at Night"))
    assert [w[:9] for w in words(a.blocks)] == ["The Quay "]


def test_names_that_look_like_something_to_leave_out():
    a = read(body(P * 6, f'<section id="related-work"><h2>Related work</h2><p>Kept. {LONG}</p></section><div class="section toc-section"><h2>Method</h2>{P}</div>',
                  '<figure id="mwAdI"><p>A figure</p></figure><p class="underline skip-ink">Kept too.</p><pre>x = 1 <span class="comment"># kept as well</span></pre>',
                  f'<section><header><h3>Later</h3></header>{P}</section><footer class="footnotes"><ol><li id="fn1">The note.</li></ol></footer>',
                  f'<section id="related-posts"><h2>Related posts</h2><p>Gone. {LONG}</p></section>'))
    text = " ".join(words(a.blocks))
    assert all(w in text for w in ("Related work", "Kept.", "Method", "A figure", "Kept too.", "# kept as well", "Later", "The note.")) and "Gone" not in text


def test_pages_in_a_form_or_without_a_body():
    assert len(read(body(P, '<x:>odd</x:><o:p>odder</o:p><a"b>', P)).blocks) >= 2
    assert len(read(page(f"<form><div><h1>The Quay at Night</h1>{P * 3}</div></form>")).blocks) == 3
    bare = f"<!DOCTYPE html><html lang=en><meta charset=utf-8><title>The Quay</title><style>p{{}}</style><header>x</header><main><p>{LONG * 3}</main>"
    assert len(read(bare.encode()).blocks) == 1


def test_tags_inside_tags():
    a = read(body(P, '<p>One <em>two <a href="/x">three <b>four</b></a></em> <a href="/y"><span>five <i>six</i></span></a><b>seven</b><i> </i><b>eight</b></p>'))
    b = a.blocks[-1]
    assert words([b]) == ["One two three four five sixseven eight"]
    assert [x.get("href") for x in b.iter("a")] == ["https://harbour.example/x", "https://harbour.example/y"] and len(list(b.iter("b"))) == 3 and len(list(b.iter("i"))) == 1
    a = read(body(P, '<a href="/card"><div><p>A card</p></div></a>', P))
    assert a.blocks[1].find("a").get("href") == "https://harbour.example/card"


def test_code_lists_and_headings():
    a = read(body(P, "<pre><div>one</div><div>  two</div></pre>", '<table><tr><td class="gutter"><pre>1\n2</pre></td><td class="code"><pre>a\nb</pre></td></tr></table>',
                  '<h2 id="c">Learning C#<a class="anchor" href="#c">#</a></h2><h3><button>Folded</button></h3>', P,
                  '<ul>loose<li>One<ul><li>Two</li></ul></li><ul><li>Three</li></ul><a href="/f">Four</a></ul>', "<dl><div><dt>Term</dt><dd>Meaning</dd></div></dl>"))
    assert [b.text for b in a.blocks if b.tag == "pre"] == ["one\n  two", "a\nb"]
    assert [b.text for b in a.blocks if b.tag in ("h2", "h3")] == ["Learning C#", "Folded"]
    assert words([next(b for b in a.blocks if b.tag == "ul")]) == ["looseOneTwoThreeFour"]
    assert [x.tag for x in next(b for b in a.blocks if b.tag == "dl")] == ["dt", "dd"]


def test_words_that_a_page_shows_twice_or_elsewhere():
    a = read(body(f"<p>{LONG}Nobody on the quay said a word.</p>", f'<div class="pullquote">{LONG}</div>', "<p><ruby>\u6f22\u5b57<rt>\u304b\u3093\u3058</rt></ruby> and "
                  '<span class="math"><math><mi>x</mi><annotation encoding="application/x-tex">x^2</annotation></math><span aria-hidden="true">x2</span></span> and '
                  'land<span class="sidenote">Dry.</span></p><noscript>Please turn on JavaScript.</noscript>', P))
    text = words(a.blocks)
    assert len(text) == 3 and text[1] == "\u6f22\u5b57(\u304b\u3093\u3058) and x^2 and land (Dry.)"


def test_pictures_that_come_later():
    pics = lambda html: [i.get("src").rsplit("/", 1)[-1] for b in read(body(P, html, P)).blocks for i in b.iter("img")]  # noqa: E731
    assert pics('<img src="data:image/gif;base64,R0"><noscript><img src="/a.jpg"></noscript><img src="data:image/gif;base64,R0"><noscript><img src="/b.jpg"></noscript>') == ["a.jpg", "b.jpg"]
    assert pics('<img src="/small.jpg" data-src="/a.jpg"><noscript><img src="/a-big.jpg"></noscript>') == ["a-big.jpg"]
    assert pics('<img src="/s.jpg" srcset="/a,w_400.jpg 400w,/b,w_1200.jpg 1200w, /c.jpg 4000w">') == ["b,w_1200.jpg"]
    assert pics('<img src="/a.jpg" srcset="/a.avif 800w">') == ["a.jpg"]
    assert words(read(body(P, '<p>Hello <img class="emoji" alt="\U0001f642" src="/e.svg"> there</p>')).blocks)[-1] == "Hello \U0001f642 there"


def test_what_stands_around_the_article():
    a = read(body("<p><a href='/pay'>Pay what you like</a></p>", P, '<figure><a href="/other"><div>Another story</div><div>Read more</div></a></figure>', P,
                  "<p><a href='/t/a'>Sea</a><a href='/t/b'>Night</a><a href='/t/c'>Harbours of the north of the country</a></p><p><a href='/all'>All posts</a></p>"))
    assert len(a.blocks) == 2
    a = read(body(P, "<p>On 3 May 2024 I left.</p>", head='<meta name="date" content="2024-05-03">'))
    assert words(a.blocks)[-1] == "On 3 May 2024 I left."
    a = read(body("<p>On 3 May 2024 I left.</p>", P, head='<meta name="date" content="2024-05-03">'))
    assert words(a.blocks)[0] == "On 3 May 2024 I left."


def test_other_languages(bench, web):
    kana = "\u6e2f\u306e\u706f\u308a\u304c\u3072\u3068\u3064\u305a\u3064\u3068\u3082\u3063\u305f\u3002" * 30
    a = read(page(f"<article><h1>\u591c\u306e\u6e2f</h1><p>{kana}</p></article>", title="\u591c\u306e\u6e2f", lang="en"))
    assert a.language == "ja" and a.words > articles.SHORTEST and not a.rtl
    arabic = "\u0623\u0636\u0648\u0627\u0621 \u0627\u0644\u0645\u064a\u0646\u0627\u0621 " * 60
    assert [read(page(f"<p>{arabic}</p>", lang=lang)).language for lang in ("en", "ar", "fa", "", "x<y")] == ["ar", "ar", "fa", "ar", "ar"]
    web["https://a.example/ja"] = page(f"<article><h1>\u591c\u306e\u6e2f</h1><p>{kana}</p></article>", title="\u591c\u306e\u6e2f", lang="ja")
    web["https://a.example/ar"] = page(f'<article><h1>\u0627\u0644\u0645\u064a\u0646\u0627\u0621</h1><p>{arabic}</p></article>', title="\u0627\u0644\u0645\u064a\u0646\u0627\u0621", lang="ar")
    job = bench.s.add_links("https://a.example/ja https://a.example/ar")
    bench.done(job)
    ja, ar = (bench.lib.book(r["book"]) for r in job.view()["results"])
    assert ja["cover"] and (ja["language"], ar["language"]) == ("ja", "ar")
    with zipfile.ZipFile(bench.lib.file(ar["id"], "epub")) as z:
        assert b'dir="rtl"' in z.read("OEBPS/article.xhtml") and b'page-progression-direction="rtl"' in z.read("OEBPS/content.opf")
    assert bench.s.produce(ja["id"], "azw3").stat().st_size > 1000 and bench.s.produce(ar["id"], "azw3").stat().st_size > 1000


@pytest.mark.parametrize("html", ["<span>" * 3000 + LONG * 3 + "</span>" * 3000, "<b>" * 3000 + LONG * 3 + "</b>" * 3000, "<div>" * 3000 + P,
                                  "<p>" + "ab <b>c</b> " * 40_000 + "</p>", "".join(f"<ul><li>{LONG}" for _ in range(800)), f"<p>{LONG}<a href='/x'>x</a></p>" * 7000,
                                  '<p class="note">' + "<i></i>" * 60_000 + LONG + "</p>", f'<img srcset="{"x" * 900_000}">' + P])
def test_huge_and_hostile_pages_are_quick(html):
    began = time.monotonic()
    a = read(page(f"<article>{P * 3}{html}</article>"))
    assert len(a.blocks) >= 3 and time.monotonic() - began < 6


# -- into the book ---------------------------------------------------------------------------------
def test_nothing_harmful_reaches_the_book(tmp_path, web):
    nasty = ('<p onclick="x()" style="background:url(http://t.example)">Text &lt;script&gt;alert(1)&lt;/script&gt; <a href="java&#10;script:x()">a</a><a href="data:text/html,x">b</a>'
             '<a href="file:///C:/x">c</a><a href="\\\\host\\share">d</a></p><script>bad()</script><iframe src="//t.example"></iframe><object data="x.swf"></object>'
             '<svg onload="x()"><script>bad()</script></svg><img src="file:///C:/x.png" onerror="x()"><h2 id="&quot;&gt;&lt;script&gt;&#1;">Head &amp; <i>shoulders</i></h2><a href="#%22%3E%3Cscript%3E">to</a>')
    web["https://a.example/x"] = body(P * 3, nasty, P, head='<meta name="author" content="A &lt;b&gt; Quill"><meta property="og:image" content="file:///C:/secret.png">')
    path, a, said = articles.fetch("https://a.example/x", tmp_path)
    with zipfile.ZipFile(path) as z:
        text, nav = z.read("OEBPS/article.xhtml").decode(), z.read("OEBPS/nav.xhtml").decode()
        for name in ("article.xhtml", "nav.xhtml", "toc.ncx", "content.opf"):
            etree.fromstring(z.read(f"OEBPS/{name}"))
    root = etree.fromstring(text.encode())
    names = {etree.QName(x).localname for x in root.iter()}
    assert not names & {"script", "iframe", "object", "svg", "style"} and "bad()" not in text + nav
    assert not any(k.startswith("on") or k == "style" for x in root.iter() for k in x.attrib)
    assert all(x.get("href").startswith(("https://a.example/", "#q-")) for x in root.iter("{*}a") if x.get("href"))
    assert "#q-0" in nav and [x.get("id") for x in root.iter("{*}h2")] == ["q-0"]
    assert set(web["asked"]) == {"https://a.example/x"}


def test_pictures_that_would_fill_the_memory(tmp_path, web, monkeypatch):
    def claims(w, h):  # a small file that says it is enormous
        import struct
        head = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
        chunk = lambda k, d: struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d))  # noqa: E731
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(b"\0" * 1000)) + chunk(b"IEND", b"")
    for bad in (claims(60_000, 60_000), claims(1000, 60_000), claims(9000, 9000), b"\x89PNG\r\n\x1a\nnothing", b"GIF89a", b"<svg/>", b""):
        assert articles._sized(bad) is None
    assert articles._sized(photo(1200, 800)) == photo(1200, 800)
    with Image.open(io.BytesIO(articles._sized(photo(3000, 1500)))) as im:
        assert im.size == (1600, 800)
    monkeypatch.setattr(articles, "ALL_PICTURES", len(photo()) + 1)
    pool = articles.ThreadPoolExecutor
    monkeypatch.setattr(articles, "ThreadPoolExecutor", lambda n: pool(1))
    for n in range(4):
        web[f"https://a.example/{n}.png"] = photo()
    web["https://a.example/x"] = body(P * 3, *(f'<img src="/{n}.png">' for n in range(4)))
    path, _, said = articles.fetch("https://a.example/x", tmp_path)
    assert said == "2 pictures couldn't be used"


def test_a_picture_that_breaks_the_connection_does_not_cost_the_article(site, tmp_path):
    site["/x"] = answer(body(P * 3, '<img src="/bad.png"><img src="/good.png">'))
    site["/bad.png"], site["/good.png"] = b"nonsense\r\n\r\n", answer(photo(), "image/png")
    path, a, said = articles.fetch(site["at"] + "/x", tmp_path)
    assert said == "1 picture couldn't be used" and "OEBPS/image0000.png" in zipfile.ZipFile(path).namelist()


def test_stopping_does_not_wait_for_every_picture(tmp_path, web, monkeypatch):
    web["https://a.example/x"] = body(P * 3, *(f'<img src="/{n}.png">' for n in range(60)))
    real = articles.Page.get
    monkeypatch.setattr(articles.Page, "get", lambda self, url, *more: (url.endswith(".png") and time.sleep(.2)) or real(self, url, *more))

    class Stop(Exception):
        pass

    def progress(f):
        if f > .2:
            raise Stop
    began = time.monotonic()
    with pytest.raises(Stop):
        articles.fetch("https://a.example/x", tmp_path, progress)
    assert time.monotonic() - began < 1.5


def test_a_formula_that_was_a_picture_keeps_its_words(tmp_path, web):
    web["https://a.example/x"] = body(P * 3, '<p>So <img class="tex" src="/f.svg" alt="E=mc^2"> it is.</p>')
    path, a, said = articles.fetch("https://a.example/x", tmp_path)
    assert "So E=mc^2 it is." in zipfile.ZipFile(path).read("OEBPS/article.xhtml").decode() and not said


def test_covers_for_long_and_foreign_names():
    for title, language in (("\u591c\u306e\u6e2f" * 30, "ja"), ("\ubc24\uc758 \ud56d\uad6c", "ko"), ("\u591c\u6e2f", "zh"), ("W" * 200, "en"), ("The Quay " * 60, "en")):
        a = articles.Article("https://a.example/x", title=title, authors=["Ada Quill"], site="Harbour Notes", language=language)
        for picture in (None, photo(), photo(300, 9000), b"broken"):
            made = articles.cover(a, picture)
            with Image.open(io.BytesIO(made)) as im:
                assert im.size == (1000, 1500)


def test_an_essay_is_a_book_of_its_own(bench, web, tmp_path):
    """Also when a book with the same title and author has only a Kindle file so far."""
    b = bench.add(story(tmp_path / "b.epub", [("One", [LONG * 30])], title="The Quay", author="Ada Quill"))
    kindle = tmp_path / "k.azw3"
    kindle.write_bytes(bench.s.produce(b, "azw3").read_bytes())
    bench.lib.delete([b])
    b = bench.add(kindle)
    web["https://a.example/q"] = page(f"<article><h1>The Quay</h1><p>{LONG * 8}</p></article>", '<meta name="author" content="Ada Quill">', "The Quay")
    job = bench.s.add_links("https://a.example/q")
    bench.done()
    (r,) = job.view()["results"]
    assert r["result"] == "added" and r["book"] != b and [f["format"] for f in bench.lib.book(b)["formats"]] == ["azw3"]


def test_a_short_link_and_the_full_one(bench, web, monkeypatch):
    web["https://a.example/q"] = page(f"<article><h1>The Quay</h1><p>{LONG * 8}</p></article>", title="The Quay")
    web["https://s.example/1"] = (web["https://a.example/q"], "text/html", "utf-8")
    real = articles.Page.get
    monkeypatch.setattr(articles.Page, "get", lambda self, url, *more: (*real(self, url, *more)[:3], "https://a.example/q"))
    for url, result in (("https://s.example/1", "added"), ("https://a.example/q", "duplicate"), ("https://s.example/1", "duplicate")):
        job = bench.s.add_links(url)
        bench.done()
        assert job.view()["results"][0]["result"] == result
    assert bench.lib.search()["total"] == 1
