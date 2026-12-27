"""What a person keeps from the web: the sites they follow, and the pages they saved to read later.

A site is followed through the feed it publishes (RSS or Atom). One without a feed is followed by the page that lists its posts; see postlist.py.
Either way, only what it gives everyone arrives. A post becomes a book when it is opened or kept."""
from __future__ import annotations

import hashlib
import html
import json
import re
import secrets
import threading
import time
import urllib.parse
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

from lxml import etree

from . import articles, postlist
from .images import on_a_card, to_jpeg
from .library import LATER
from .util import QuireError, local

FEED_BYTES, SITES, POSTS, LOOKS, PICTURES = 6_000_000, 100, 40, 8, 60
STALE = 3600  # seconds after which a site is looked at again
NO_POSTS = "Quire couldn't find a feed or a list of posts on that site, so it can't follow it. You can still paste links to its pages."
NO_LETTER = "Quire couldn't find a newsletter that belongs to that Substack profile. Open the newsletter itself and paste its address."
_ICON = re.compile(r"favicon|(?:^|[/_-])(?:apple-touch-)?icon[^/]*$", re.I)
_FEED = re.compile(r"application/(?:rss|atom)\+xml", re.I)


def _plain(text: str) -> str:
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text or "")
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", html.unescape(text))).split())


def _when(text: str) -> str:
    text = (text or "").strip()
    try:
        d = datetime.fromisoformat(text)
    except ValueError:
        try:
            d = parsedate_to_datetime(text)
        except (ValueError, TypeError):
            return ""
    return (d if d.tzinfo else d.replace(tzinfo=UTC)).astimezone(UTC).isoformat(timespec="seconds")


def key_of(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()[:20]


def _picture(el, at: str, body: str) -> str:
    """The picture a post comes with, or the first one in it."""
    for c in el.iter():
        kind = f"{c.get('type') or ''} {c.get('medium') or ''}" if isinstance(c.tag, str) else ""
        if c is not el and c.get("url") and (local(c) == "thumbnail" or local(c) in ("content", "enclosure") and "image" in kind):
            return urllib.parse.urljoin(at, c.get("url"))
    for tag in re.findall(r"<img\b[^>]*>", html.unescape(body) if "<img" not in body else body, re.I)[:5]:
        src = re.search(r"""\bsrc=["']([^"']+)""", tag)
        if src and not re.search(r"""\b(?:width|height)=["']?[1-9]\b|gravatar|pixel|emoji|feedburner""", tag, re.I):
            return urllib.parse.urljoin(at, html.unescape(src[1]))
    return ""


def parse(data: bytes, at: str) -> tuple[str, list[dict]] | None:
    """(the site's name, its posts, the latest first), or None when this isn't a feed."""
    try:
        root = etree.fromstring(data, etree.XMLParser(recover=True, resolve_entities=False, no_network=True))
    except (etree.XMLSyntaxError, ValueError):
        return None
    if root is None or local(root) not in ("rss", "RDF", "feed"):
        return None
    atom = local(root) == "feed"
    head = root if atom else next((e for e in root if local(e) == "channel"), root)
    say = lambda el, *names: next(("".join(c.itertext()) for n in names for c in el if local(c) == n and "".join(c.itertext()).strip()), "")  # noqa: E731
    posts = []
    for el in root.iter():
        if local(el) != ("entry" if atom else "item"):
            continue
        links = [c for c in el if local(c) == "link"]
        link = next((c.get("href") for c in links if c.get("href") and c.get("rel", "alternate") == "alternate"), "") or next((c.text for c in links if c.text), "") or ""
        url = urllib.parse.urljoin(at, link.strip())
        title = _plain(say(el, "title"))
        if not url.startswith(("http://", "https://")) or not title:
            continue
        full, brief = say(el, "encoded", "content"), say(el, "description", "summary")
        whole, short = _plain(full), _plain(brief)
        body = whole or short
        posts.append({"url": articles.tidy(url), "title": title[:300], "date": _when(say(el, "pubDate", "published", "date", "updated")),
                      "about": (whole if len(whole) > 200 else short or whole)[:700], "picture": _picture(el, at, full or brief)[:2000], "words": len(body.split()) if len(body) > 1500 else 0})  # a short one is only the start
    posts.sort(key=lambda p: p["date"], reverse=True)
    return _plain(say(head, "title"))[:80] or urllib.parse.urlsplit(at).hostname, posts[:POSTS]


def _feeds_in(tree) -> list[str]:
    named = [] if tree is None else [e.get("href") for e in tree.iter("link") if _FEED.search(e.get("type") or "") and e.get("href")]
    return sorted(named, key=lambda u: "comment" in u.lower())


def _first_feed(links: list[str]) -> tuple[str, str, list[dict]] | None:
    for link in links:
        try:
            data, _, _, there = articles.Page(link).get(link, FEED_BYTES, 10)
        except QuireError:
            continue
        if found := parse(data, there):
            return there, *found
    return None


def _on_substack(url: str) -> str:
    """The address of the newsletter when this is its writer's profile on Substack, and otherwise the address as it is.

    substack.com itself lists what strangers wrote today, which looks like the posts of a site."""
    p = urllib.parse.urlsplit(url)
    if (p.hostname or "").removeprefix("www.") != "substack.com":
        return url
    if not (who := re.match(r"/@([\w.-]+)", p.path)):
        raise QuireError("That page is Substack's own. Paste the address of a newsletter on it, or of its writer's profile.")
    data = articles.Page(url).get(f"https://substack.com/api/v1/user/{who[1]}/public_profile", FEED_BYTES, 15)[0]
    try:
        name = json.loads(data)["primaryPublication"]["subdomain"]
    except (ValueError, KeyError, TypeError):
        name = ""
    if not isinstance(name, str) or not re.fullmatch(r"[\w-]+", name):
        raise QuireError(NO_LETTER)
    return f"https://{name}.substack.com/"


def feed_of(url: str) -> tuple[str, str, list[dict]]:
    """(the address to look at from now on, the site's name, its posts), from the address of the feed or of any page of the site.

    The address is that of the feed, or of the page that lists the posts when there is no feed."""
    if re.match(r"/@", urllib.parse.urlsplit(url).path):
        url = _on_substack(url)
    data, _, charset, at = articles.Page(url).get(url, FEED_BYTES, 15)
    if found := parse(data, at):
        return at, *found
    if (there := _on_substack(at)) != at:  # some links to a post or a person only lead to the profile
        return feed_of(there)
    page = postlist.page_of(data, charset) if data.strip() else None
    guesses = [urllib.parse.urljoin(at, u) for u in [*_feeds_in(page), "/feed", "/rss.xml", "/atom.xml", "/index.xml", "/feed.xml"]]
    if found := _first_feed(list(dict.fromkeys(guesses))[:7]):
        return found
    if page is None:
        raise QuireError(NO_POSTS)
    # The first page often has only the latest posts, and any other page may have none.
    best, names = (at, postlist.posts_in(page, at)), {at: postlist.name_of(page, at)}
    front = urllib.parse.urlsplit(at).path in ("", "/")
    more = postlist.lists_in(page, at) if front or not best[1] else []
    if not front and not best[1]:
        more.insert(0, urllib.parse.urljoin(at, "/"))
    for link in more:
        try:
            data, _, charset, there = articles.Page(link).get(link, FEED_BYTES, 10)
        except QuireError:
            continue
        if (other := postlist.page_of(data, charset)) is None:
            continue
        if found := _first_feed([u for f in _feeds_in(other)[:2] if (u := urllib.parse.urljoin(there, f)) not in guesses]):
            return found
        posts, names[there] = postlist.posts_in(other, there), postlist.name_of(other, there)
        if posts and len(posts) >= len(best[1]):  # as many now, but the first page will let go of the older ones
            best = there, posts
    if not best[1] or not postlist.certain(best[1], best[0]) and not _written(best[1][:3]):
        raise QuireError(NO_POSTS)
    return best[0], names[at if front else best[0]], best[1]


def _written(posts: list[dict]) -> bool:
    """Whether most of these pages say when they were written, as posts do."""
    dates = []
    for p in posts:
        try:
            data, _, charset, at = articles.Page(p["url"]).get(p["url"], 3_000_000, 10)
            dates.append(articles.read(articles.decoded(data, charset), at).date)
        except QuireError:
            continue
    return sum(map(bool, dates)) >= 2


def posts_at(data: bytes, charset: str, at: str) -> list[dict] | None:
    """The posts at an address that is followed, whether that is a feed or a page. None if it has neither."""
    if found := parse(data, at):
        return found[1]
    page = postlist.page_of(data, charset) if data.strip() else None
    return (postlist.posts_in(page, at) if page is not None else None) or None


def _shared(page, at: str) -> tuple[str, bool]:
    """(the picture a page shows when somebody shares it, whether that is only the site's icon). Without one, the icon."""
    said = {(m.get("property") or m.get("name") or "").lower(): (m.get("content") or "").strip() for m in page.iter("meta")}
    if url := said.get("og:image") or said.get("og:image:url") or said.get("twitter:image"):
        return urllib.parse.urljoin(at, url), bool(_ICON.search(urllib.parse.urlsplit(url).path))
    icons = [(e.get("rel") or "", e.get("sizes") or "", e.get("href")) for e in page.iter("link") if re.search(r"\bicon\b|apple-touch-icon", e.get("rel") or "", re.I) and "mask" not in (e.get("rel") or "") and e.get("href") and not re.search(r"\.svg\b|^data:", e.get("href"), re.I)]
    size = lambda i: int(m[0]) if (m := re.search(r"\d+", i[1])) else 180 if "apple" in i[0].lower() else 32  # noqa: E731
    return urllib.parse.urljoin(at, max(icons, key=size)[2] if icons else "/favicon.ico"), True


class WebShelf:
    def __init__(self, service):
        self.service, self.lib = service, service.lib
        self._lock = threading.RLock()
        self._failed: set[str] = set()  # posts whose picture couldn't be fetched

    # -- sites -----------------------------------------------------------------------
    def _sites(self) -> list[dict]:
        return self.lib.setting("sites", [])

    def following(self, look: bool = True) -> dict:
        sites = self._sites()
        old = [s["id"] for s in sites if time.time() - s["checked"] > STALE]
        if look and old:
            self.service.errands.add("sites", lambda: self.check(old))
        have = self._books_by_page()
        posts = [{**p, "key": key_of(p["url"]), "site": s["id"], "book": have.get(articles.same_page(p["url"]))} for s in sites for p in s["posts"]]
        posts.sort(key=lambda p: p["date"], reverse=True)
        sent = {b["id"] for b in self.lib.rows({p["book"] for p in posts if p["book"]}) if b["aboard"]}
        kept = {r[0] for r in self.lib.db.execute("SELECT book FROM listed JOIN lists ON lists.id=listed.list WHERE lists.name=?", (LATER,))}
        due = 0
        for n, p in enumerate(posts):
            file = self._file(p["key"])
            p["sent"], p["kept"] = p["book"] in sent, p["book"] in kept
            p["art"] = file.exists() and file.stat().st_size > 0
            if n < PICTURES and not file.exists() and p["key"] not in self._failed:
                due += 1
                self.service.errands.add(f"post {p['key']}", lambda p=p: self._fetch(p), 6)
        return {"sites": [{"id": s["id"], "name": s["name"], "own": s.get("own", s["name"]), "url": s["url"], "problem": s.get("problem", ""), "look": s.get("look", 0), "new": sum(p["new"] for p in s["posts"])} for s in sites],
                "posts": posts, "checking": bool(old), "pictures": due}

    def _file(self, key: str):
        return self.service.cache / f"post-{key}.jpg"

    def art(self, key: str):
        """The picture for a post's cover, if there is one here."""
        file = self._file(key) if re.fullmatch(r"[0-9a-f]{20}", key) else None
        return file if file and file.exists() and file.stat().st_size else None

    def _fetch(self, post: dict) -> None:
        try:
            url, icon, page = post.get("picture"), False, None
            if not url or not post["date"]:
                data, _, charset, at = articles.Page(post["url"]).get(post["url"], 3_000_000, 12)
                if (page := postlist.page_of(data, charset)) is not None and not post["date"]:
                    self._dated(post["url"], articles.read(articles.decoded(data, charset), at).date)
                if not url and page is not None:
                    url, icon = _shared(page, at)
            data = articles.Page(url).get(url, 15_000_000, 12)[0] if url else b""
            jpeg = on_a_card(data) if icon else to_jpeg(data, (900, 900), 84)
        except QuireError:
            self._failed.add(post["key"])  # not again until Quire is opened the next time
            return
        file = self._file(post["key"])
        part = file.with_suffix(f".{secrets.token_hex(4)}.part")
        part.write_bytes(jpeg or b"")
        part.replace(file)

    def _dated(self, url: str, day: str) -> None:
        """A list may leave out when a post was written. The post itself often says."""
        if day:
            with self._lock:
                sites = self._sites()
                for p in (p for s in sites for p in s["posts"] if p["url"] == url and not p["date"]):
                    p["date"] = postlist.noon(day)
                self.lib.set_setting("sites", sites)

    def _books_by_page(self) -> dict[str, int]:
        return {articles.same_page(u): b for b, u in self.lib.db.execute("SELECT book, value FROM identifiers WHERE kind='url'") if u.startswith("http")}

    def follow(self, text: str) -> dict:
        links = articles.links_in(text)
        if len(links) != 1:
            raise QuireError("Paste the address of one site, such as https://example.com.")
        if len(self._sites()) >= SITES:
            raise QuireError(f"Quire follows up to {SITES} sites.")
        feed, name, posts = feed_of(links[0])
        with self._lock:
            sites = self._sites()
            if had := next((s for s in sites if articles.same_page(s["feed"]) == articles.same_page(feed)), None):
                raise QuireError(f"You already follow {had['name']}.")
            # Everything a site ever wrote isn't news. The latest few are.
            used = [s.get("look", 0) for s in sites]
            one = {"id": secrets.token_hex(4), "look": min(range(LOOKS), key=lambda n: (used.count(n), n)), "name": name, "url": links[0], "feed": feed, "checked": time.time(), "posts": [{**p, "new": i < 3} for i, p in enumerate(posts)]}
            self.lib.set_setting("sites", [*sites, one])
        return {"id": one["id"], "name": name}

    def rename(self, ident: str, name: str) -> dict:
        """Call a site something else in Quire. Without a name it gets its own back."""
        with self._lock:
            sites = self._sites()
            if (one := next((s for s in sites if s["id"] == ident), None)) is None:
                raise QuireError("You don't follow that site any more.")
            one.setdefault("own", one["name"])
            one["name"] = " ".join(name.split())[:80] or one["own"]
            self.lib.set_setting("sites", sites)
        return {"id": ident, "name": one["name"]}

    def unfollow(self, ident: str) -> None:
        with self._lock:
            self.lib.set_setting("sites", [s for s in self._sites() if s["id"] != ident])

    def check(self, only: list[str] | None = None) -> None:
        """Look for new posts. A site that can't be reached keeps what it had."""
        for s in self._sites():
            if only is not None and s["id"] not in only:
                continue
            try:
                data, _, charset, at = articles.Page(s["feed"]).get(s["feed"], FEED_BYTES, 15)
                found, problem = posts_at(data, charset, at), ""
            except QuireError as e:
                found, problem = None, str(e)
            with self._lock:
                sites = self._sites()
                for x in sites:
                    if x["id"] == s["id"]:
                        x["checked"], x["problem"] = time.time(), problem or ("" if found else "Its posts couldn't be read.")
                        if found:
                            seen = {p["url"]: p for p in x["posts"]}
                            # One that arrives without a date is from about now.
                            x["posts"] = [{**p, "date": p["date"] or (seen[p["url"]]["date"] if p["url"] in seen else datetime.now(UTC).isoformat(timespec="seconds")), "new": seen[p["url"]]["new"] if p["url"] in seen else True} for p in found]
                self.lib.set_setting("sites", sites)

    def seen(self, urls: list[str]) -> None:
        with self._lock:
            sites = self._sites()
            for p in (p for s in sites for p in s["posts"] if p["url"] in urls):
                p["new"] = False
            self.lib.set_setting("sites", sites)

    # -- pages to read later ------------------------------------------------------------
    def list_id(self) -> int:
        """The list that saved pages go on."""
        with self._lock:
            return next((x["id"] for x in self.lib.lists() if x["name"] == LATER), None) or self.lib.save_list(None, LATER)

    def later(self) -> dict:
        found = next((x["id"] for x in self.lib.lists() if x["name"] == LATER), None)
        ids = [r[0] for r in self.lib.db.execute("SELECT book FROM listed WHERE list=? ORDER BY added DESC, book DESC", (found,))] if found else []
        by = {b["id"]: b for b in self.service.ideas.extras([b for b in self.lib.rows(ids) if b["status"] != "read"])}
        pages = dict(self.lib.db.execute("SELECT book, value FROM identifiers WHERE kind='url'").fetchall())
        return {"list": found, "books": [{**by[i], "from": (urllib.parse.urlsplit(pages.get(i, "")).hostname or "").removeprefix("www.")} for i in ids if i in by]}

    def key(self) -> str:
        """What the button in the browser shows, so that no website can save pages by itself."""
        with self._lock:
            if not (key := self.lib.setting("save_key")):
                self.lib.set_setting("save_key", key := secrets.token_urlsafe(18))
            return key
