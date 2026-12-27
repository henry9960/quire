"""The posts of a site that publishes no feed, read from the page that lists them.

A post in such a list has a link, a title and nearly always a date, in a piece of the page of its own. That is all this goes by, so nothing here is about any one site."""
from __future__ import annotations

import re
import urllib.parse
from collections import Counter

from .articles import _MONTH, _MONTHS, _day, _metas, decoded, same_page, tidy
from .epub import parse_html
from .util import QuireError, local

MOST = 40
# Where sites keep all of their posts, when the first page has only the latest.
LISTS = re.compile(r"^(?:all-?)?(?:posts?|blogs?|articles?|essays?|writings?|archives?|notes?|news|journal|stories|newsletters?)(?:\.html?|\.php)?$", re.I)
# Parts of an address that no post has.
_NOT_POSTS = re.compile(r"^(?:tags?|categor(?:y|ies)|topics?|labels?|authors?|people|pages?|search|about(?:-?(?:us|me))?|contact(?:-?us)?|privacy(?:-policy)?|terms(?:-of-\w+)?|legal|cookies?|log-?in|sign-?(?:in|up)|register|account|subscribe|"
                        r"rss|feed|atom|cart|shop|careers|jobs|pricing|help|faq|now|uses|index(?:\.\w+)?|cdn-cgi)$", re.I)
_FILE = re.compile(r"\.(?:pdf|zip|png|jpe?g|gif|svg|webp|mp[34]|xml|json|css|js|epub|mobi)$", re.I)
_MORE = re.compile(r"^(?:(?:read|see|view|show|learn)\b.{0,20}|more|continue(?: reading)?|full (?:post|story)|comments?|\d+ comments?|permalink|link|share|older|newer|next|previous|home|[\W\d]*)$", re.I)
_PLAIN_NAMES = re.compile(r"^(?:home(?:page)?|index|blog|posts?|articles?|essays?|writings?|archives?|news(?:room)?|notes|welcome|all posts|untitled|latest)$", re.I)
_DAY_OF_YEAR = re.compile(rf"^\W*(?:{_MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?|(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MONTH})\b(?!,?\s*\d)", re.I)
_IN_ADDRESS = re.compile(r"/((?:19|20)\d\d)/(\d{1,2})(?:/(\d{1,2}))?(?=/|$)")
_OUTSIDE = {"nav", "footer", "aside", "form", "script", "style", "noscript", "template", "svg", "button", "select"}
_BLOCKS = {"p", "li", "td", "dd", "figcaption", "blockquote"}
_HEADS = {"h1", "h2", "h3", "h4", "h5", "h6"}


def _text(el) -> str:
    """What an element says, with a space between its parts: a date and a title that stand under each other are two things."""
    return " ".join(" ".join(_pieces(el)).split())


def _pieces(el):
    if not isinstance(el.tag, str) or local(el) in ("script", "style", "svg", "noscript", "template"):
        return
    if el.text:
        yield el.text
    for c in el:
        yield from _pieces(c)
        if c.tail:
            yield c.tail


def noon(day: str) -> str:
    """At noon, so that it is the same day nearly everywhere."""
    return f"{day}-01"[:10] + "T12:00:00+00:00" if day else ""


def _date_in(text: str, year: str) -> str:
    if day := _day(text):
        return day
    if year and (m := _DAY_OF_YEAR.search(text)):  # under a heading with the year
        month, n = (m[1], m[2]) if m[1] else (m[4], m[3])
        return _day(f"{year}-{_MONTHS[month[:3].lower()]:02d}-{int(n):02d}")
    return ""


def _beside(el) -> str:
    """What stands right before a link, or right after it in the same line, when it belongs to no other link."""
    prior = el.getprevious()
    before = (prior.tail or "") if prior is not None else (el.getparent().text or "")
    if prior is not None and not before.strip() and local(prior) not in ("a", "br") and next(prior.iter("a"), None) is None:
        before = _text(prior)
    after = el.tail or ""
    following = el.getnext()
    if not after.strip() and following is not None and local(following) in ("time", "span", "small", "em", "i"):
        after = _text(following)
    return next((t for t in (before, after) if t.strip() and len(t) < 80 and re.search(r"\d", t)), "")


def _items(root, at: str, titles: bool) -> list[dict]:
    here, home = same_page(at), (urllib.parse.urlsplit(at).hostname or "").removeprefix("www.")
    base = root.find(".//base[@href]")
    start = urllib.parse.urljoin(at, base.get("href")) if base is not None else at
    links, year, years = [], "", {}
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        name = local(el)
        if name != "a":
            if name in _HEADS | {"dt", "summary", "strong", "b", "p", "div", "span", "li"} and re.fullmatch(r"\W*(?:19|20)\d\d\W*", t := (el.text or "").strip()) and len(el) <= 1:
                year = re.sub(r"\D", "", t)
            continue
        if any(local(p) in _OUTSIDE for p in el.iterancestors()) or not (href := (el.get("href") or "").strip()) or href.startswith("#"):
            continue
        try:
            p = urllib.parse.urlsplit(url := urllib.parse.urljoin(start, href))
            if p.scheme not in ("http", "https") or (p.hostname or "").removeprefix("www.") != home:
                continue
            url = tidy(url)
        except (ValueError, UnicodeError, AttributeError):
            continue
        parts = [x for x in p.path.split("/") if x]
        if same_page(url) == here or not parts and not p.query or any(_NOT_POSTS.match(x) for x in parts) or _FILE.search(p.path) or len(parts) == 1 and LISTS.match(parts[0]):
            continue
        links.append((el, url))
        years[el] = year
    # Where titles are headings, a link that isn't in one leads to the kind of post, or to its author.
    headed = {same_page(u) for a, u in links if any(local(h) in _HEADS for h in (*a.iterancestors(), *a.iter()) if isinstance(h.tag, str))}
    if titles and len(headed) >= 2 and len(headed) * 3 >= len({same_page(u) for _, u in links}):
        links = [(a, u) for a, u in links if same_page(u) in headed]
    linked = Counter()  # how much of a paragraph is links
    for a, _ in links:
        linked[next((b for b in a.iterancestors() if local(b) in _BLOCKS), None)] += len(_text(a))
    links = [(a, u) for a, u in links if (b := next((b for b in a.iterancestors() if local(b) in _BLOCKS), None)) is None or local(b) != "p" or len(_text(b)) - linked[b] < 100]
    # How many different posts each piece of the page has links to. The largest one with a single post is that post's own.
    inside: dict = {}
    for el, url in links:
        for box in el.iterancestors():
            inside.setdefault(box, set()).add(same_page(url))
    found: dict[str, dict] = {}
    for el, url in links:
        key, box = same_page(url), el
        for up in el.iterancestors():
            if len(inside[up]) > 1 or local(up) in ("body", "main", "html"):
                break
            box = up
        if key in found:
            continue
        if box is el and (around := next((b for b in el.iterancestors() if local(b) in _BLOCKS), None)) is not None and len(_text(around)) - linked[around] > 100:
            continue  # a link in the middle of a text
        mine = [a for a, u in links if same_page(u) == key and (a is box or box in a.iterancestors())]
        heads = [h for h in box.iter(*_HEADS) if _text(h)]
        said = [_text(a) for a in mine]
        title = _text(heads[0]) if heads else next((t for t in said if t and not _MORE.match(t)), "")
        day = next((d for t in box.iter("time") if (d := _day(t.get("datetime") or "") or _date_in(_text(t), years[el]))), "")
        whole = _text(box)
        rest = whole.replace(title, " ", 1) if title else whole
        if not day and (m := _IN_ADDRESS.search(urllib.parse.urlsplit(url).path)):
            day = _day("-".join(x for x in m.groups() if x))
        day = day or _date_in(rest, years[el]) or _date_in(_beside(box), years[el])
        if not heads and day and len(title) > 12:  # the link may hold the date as well
            bare = re.sub(r"^\W*(?:(?:19|20)\d\d[-/.]\d{1,2}(?:[-/.]\d{1,2})?|" + _MONTH + r"\s+\d{1,2}(?:,?\s+(?:19|20)\d\d)?|\d{1,2}\s+" + _MONTH + r"(?:,?\s+(?:19|20)\d\d)?)\W+", "", title, flags=re.I)
            title = bare if len(bare) > 2 else title
        if len(title) < 2 or _MORE.match(title):
            continue
        about = max((_text(p) for p in box.iter("p")), key=len, default="")
        pic = next((src for i in box.iter("img") if (src := i.get("src") or i.get("data-src") or "") and not src.startswith("data:") and not re.match(r"[1-9]\d?$", i.get("width") or "")), "")
        found[key] = {"url": url, "title": title[:300], "date": noon(day), "about": about[:700] if len(about) > 40 and about != title else "", "picture": urllib.parse.urljoin(start, pic)[:2000] if pic else "", "words": 0,
                      "_in": re.sub(r"\d+", "0", urllib.parse.urlsplit(url).path.rstrip("/").rpartition("/")[0]), "_card": local(box) == "article" or bool(heads), "_row": local(box) in ("li", "tr", "dd")}
    return list(found.values())


def posts_in(root, at: str) -> list[dict]:
    """The posts that a page lists, the latest first, or none when it doesn't look like a list of posts."""
    # Read both ways, and the one that finds more dates is right.
    items = max((_items(root, at, titles) for titles in (True, False)), key=lambda found: sum(bool(i["date"]) for i in found[:MOST]))
    dated = [i for i in items if i["date"]]
    parts = [x for x in urllib.parse.urlsplit(at).path.split("/") if x]
    if len(dated) >= 2 and len(dated) * 4 >= len(items) or dated and len(items) <= 3:
        # Those without a date come along when they are kept in the same place as the others.
        homes = Counter(i["_in"] for i in dated)
        chosen = [i for i in items if i["date"] or homes[i["_in"]] >= 2 and i["_in"]]
        chosen.sort(key=lambda i: i["date"], reverse=True)
    elif items:
        where, _ = Counter(i["_in"] for i in items).most_common(1)[0]
        chosen = [i for i in items if i["_in"] == where]
        named = any(LISTS.match(x) for x in [*parts, *where.split("/")])
        cards, rows = all(i["_card"] for i in chosen), sum(i["_row"] for i in chosen)
        if not (named and (cards or len(chosen) >= 3) or cards and len(chosen) >= 6 or rows >= 5 and rows * 5 >= len(items) * 3):
            return []
    else:
        return []
    return [{k: v for k, v in i.items() if not k.startswith("_")} for i in chosen[:MOST]]


def certain(posts: list[dict], at: str) -> bool:
    """Whether they can only be posts: they have dates, or an address such as /blog or /essays. A shop lists its products in the same way."""
    return any(p["date"] for p in posts) or any(LISTS.match(x) for u in [at, posts[0]["url"]] for x in urllib.parse.urlsplit(u).path.split("/") if x)


def name_of(root, at: str) -> str:
    host = (urllib.parse.urlsplit(at).hostname or "").removeprefix("www.")
    said = _metas(root)
    title = root.find(".//title")
    for text in (said.get("og:site_name"), said.get("application-name"), _text(title) if title is not None else ""):
        for part in re.split(r"\s+[|\\\u00b7\u2022\u2013\u2014:-]+\s+", " ".join((text or "").split())):
            if 1 < len(part) <= 50 and not _PLAIN_NAMES.match(part):
                return part
    return host


def lists_in(root, at: str) -> list[str]:
    """Pages of the site that may have all of its posts."""
    home, found = (urllib.parse.urlsplit(at).hostname or "").removeprefix("www."), []
    for a in root.iter("a"):
        try:
            p = urllib.parse.urlsplit(url := urllib.parse.urljoin(at, (a.get("href") or "").strip()))
            parts = [x for x in p.path.split("/") if x]
            if p.scheme in ("http", "https") and (p.hostname or "").removeprefix("www.") == home and len(parts) == 1 and LISTS.match(parts[0]) and same_page(url) != same_page(at):
                found.append(tidy(url))
        except (ValueError, UnicodeError, AttributeError):
            continue
    return list(dict.fromkeys(found))[:3]


def page_of(data: bytes, charset: str = ""):
    """The page, ready to be read, or None."""
    try:
        root = parse_html(decoded(data, charset))
    except (QuireError, ValueError):
        return None
    for el in root.iter():
        if isinstance(el.tag, str):
            el.tag = local(el).lower() or "span"
    return root
