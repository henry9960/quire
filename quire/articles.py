"""Turning a web page into a book: paste a link, and its title, author, date, words and pictures are filled in.

Only the page that was asked for and its pictures are fetched, once. What a sign-in or a paywall hides stays hidden.
"""
from __future__ import annotations

import html
import http.client
import io
import json
import logging
import re
import socket
import sys
import threading
import time
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from lxml import etree
from PIL import Image, ImageDraw, ImageFont, ImageOps

from .build import CSS, EpubBuilder
from .convert import _add_image
from .epub import parse_html
from .images import KINDS as PICTURE_KINDS
from .images import to_jpeg
from .meta import Meta
from .sources import KINDS, Web, _public
from .text import decode_text
from .util import QuireError, fold, language_tag, local, split_authors
from .xhtml import _Tree

log = logging.getLogger("quire")
MOST = 30              # links in one go
PICTURES = 80          # in one article
PICTURE_BYTES = 12_000_000
ALL_PICTURES = 120_000_000
PAGE_BYTES = 15_000_000
BOOK_BYTES = 60_000_000
SHORTEST = 80          # words. With fewer, the page wasn't an article, or its words come from a program Quire doesn't run
DEEPEST = 120

# Never part of the words.
SKIP = {"script", "style", "input", "select", "textarea", "template", "iframe", "object", "embed", "svg", "canvas", "video", "audio", "head", "title", "link",
        "meta", "map", "annotation", "annotation-xml", "rp"}
AROUND = {"nav", "footer", "form", "dialog", "menu"}  # beside the words, unless nearly everything is in there
INLINE = {"a", "b", "strong", "i", "em", "u", "s", "del", "ins", "sub", "sup", "code", "kbd", "samp", "small", "q", "cite", "abbr", "var", "dfn"}
AS = {"mark": "strong", "strike": "s", "tt": "code"}
KEPT = INLINE | set(AS)
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCKS = HEADINGS | {"p", "div", "section", "article", "main", "header", "footer", "nav", "form", "dialog", "menu", "fieldset", "aside", "ul", "ol", "li", "dl", "dt",
                     "dd", "blockquote", "pre", "figure", "figcaption", "table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption", "hr", "address",
                     "details", "summary", "center", "body"}
_JUNK = re.compile(r"(?:^| )(?:comments?|commentlist|disqus|respond|related|recommend(?:ed|ations)?|newsletter|subscribe|subscription|signup|promo|sponsor(?:ed)?|"
                   r"adverts?|advertisement|ads?|ad ?(?:slot|unit|container|banner|wrapper)|cookies?|consent|popup|modal|sidebar|infobox|navbox|ambox|hatnote|catlinks|sr only|visually hidden|"
                   r"screen reader text|print footer|jp relatedposts)(?: |$)")
_LINKS = re.compile(r"(?:^| )(?:nav|navbar|navigation|menu|breadcrumbs?|share|sharing|sharedaddy|social|syndicate|toolbar|pagination|skip (?:link|nav|to)|skiplink|"
                    r"editsection|noprint|toc|byline|postmeta)(?: |$)")  # never much text, so with much text the name means something else
_JUNK_HEADS = re.compile(r"^(?:comments?|\d+ comments|related(?: (?:posts?|articles?|stories|reading|content))?|recommended.*|share.*|subscribe.*|newsletter|sponsors?|"
                         r"advertisement|navigation|menu|table of contents|contents|sidebar|toc)$")
_DISCUSSION = re.compile(r"(?:^| )(?:comments|comment list|commentlist|disqus thread)(?: |$)")
_ELSEWHERE = re.compile(r"(?:^| )(?:comments?|commentlist|disqus|respond|related|recommend(?:ed|ations)?|sidebar|widget|teaser|more stories|read next|popular|trending)(?: |$)")
_ASIDE = re.compile(r"(?:^| )(?:note|sidenote|marginnote|margin note|pullquote|pull quote)(?: |$)")
_BODY = re.compile(r"(?:^| )(?:entry content|post content|article content|article body|post body|story body|markdown body|markdown|prose|e content|mw parser output|body markup)(?: |$)")
_NOTES = re.compile(r"(?:^| )(?:foot ?notes?|end ?notes?|references|bibliography)(?: |$)")
_GUTTER = re.compile(r"(?:^| )(?:gutter|lineno|linenos|line numbers?|linenumbers?)(?: |$)")
_FORMULA = re.compile(r"(?:^| )(?:tex|latex|math|equation|formula)(?: |$)")
_CJK = re.compile("[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_MONTH = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?")
_MONTH_ONLY = re.compile(rf"\b{_MONTH},?\s+((?:19|20)\d\d)\b", re.I)
_DAY_FIRST = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH},?\s+((?:19|20)\d\d)\b", re.I)
_MONTH_FIRST = re.compile(rf"\b{_MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+((?:19|20)\d\d)\b", re.I)
_YEAR_FIRST = re.compile(r"(?<!\d)((?:19|20)\d\d)(?:[-/](\d{1,2})(?:[-/](\d{1,2}))?(?!\d)|\s*\u5e74\s*(\d{1,2})\s*\u6708(?:\s*(\d{1,2})\s*\u65e5)?)")
# What may stand beside a date that says when the page was written. Anything else, and it is the date of something else.
_WITH_DATE = re.compile(r"^(?:\W|\d{1,2}:\d\d(?::\d\d)?|(?:first |originally )?(?:published|posted|written|released)(?: (?:on|at|in))?|on|at|date|[ap]\.?m\.?|gmt|utc|bst|[ecmp][sd]?t|"
                        r"(?:mon|tues?|wed(?:nes)?|thur?s?|fri|sat(?:ur)?|sun)(?:day)?|\u516c\u958b(?:\u65e5)?|\u6295\u7a3f\u65e5?|\d{1,3} min(?:ute)?s?(?: read)?)*$", re.I)
_LATER = re.compile(r"\b(?:updated?|modified|edited|revised|changed|last)\b", re.I)
_READ = re.compile(r"\s*\b\d{1,3}\s*(?:min(?:ute)?s?)\.?\s+read\b\.?", re.I)
_BY = re.compile(r"(?:^|[.!?|:\u2013\u2014-]\s*|\b(?:[Ee]ssay|[Pp]ost|[Aa]rticle|[Ss]tory|[Bb]log|[Ww]ritten|[Nn]otes) )[Bb]y ([A-Z][\w\u2019'.-]+(?: [A-Z][\w\u2019'.-]*){1,3}?)\.?\s*$")
_NOBODY = re.compile(r"(?:the )?(?:site |web ?)?(?:admin(?:istrator)?|editors?|editorial|staff|guest|author|webmaster|root|user|anonymous|unknown|none|null|undefined|n/?a|default|"
                     r"wordpress|contributors?|test|demo)(?: ?(?:team|staff|board|writers?|author|post|contributors?|user|\d+))?", re.I)
_NAME_PART = r"(?:[A-Z][\w\u2019'.-]*|d[aei]|v[ao]n|de[nr]|l[ae]|and|&)"
_JOB = re.compile(r",\s*(?:[^,]*\b)?(?:editors?|writer|reporter|correspondent|columnist|contributor|staff|journalist|producer)\b.*$", re.I)
_SEPARATOR = r"(?:\s+[|\u00b7\u2022\u2013\u2014\u00ab\u00bb:/-]+\s+|\s*[|\u00ab\u00bb]\s*|:\s+)"
_TRACKING = re.compile(r"^(?:utm_\w+|fbclid|gclid|dclid|msclkid|mc_cid|mc_eid|igshid|ref_src)$", re.I)
_LINK = re.compile(r"^(?:https?://\S+|(?:[\w-]+\.)+[a-z]{2,}(?:[/?#]\S*)?)$", re.I)
STYLE = CSS + b"""p.by { text-indent: 0; font-size: .9em; }
p.by + p.by { margin-top: .2em; }
p.start { text-indent: 0; margin-top: 1.6em; }
p.aside { text-indent: 0; font-style: italic; text-align: right; margin: .5em 0 1em 20%; }
div.pic { text-align: center; margin: 1em 0; }
figure { margin: 1em 0; text-align: center; }
figcaption { font-size: .85em; margin-top: .4em; text-align: center; }
pre { white-space: pre-wrap; font-size: .85em; margin: 1em 0; }
ul, ol { margin: .8em 0; }
td, th { padding: .2em .5em; vertical-align: top; text-align: left; }
li p, dd p, td p, th p { text-indent: 0; }
hr { margin: 1.5em 25%; }
"""
RIGHT = b"""h1, h2, h3, td, th { text-align: right; }
p.aside { text-align: left; margin: .5em 20% 1em 0; }
"""


@dataclass
class Article:
    url: str
    title: str = ""
    authors: list[str] = field(default_factory=list)
    site: str = ""
    date: str = ""
    description: str = ""
    language: str = ""
    tags: list[str] = field(default_factory=list)
    picture: str = ""
    part: bool = False       # the page says that the rest is for subscribers
    rtl: bool = False
    blocks: list = field(default_factory=list, repr=False)

    @property
    def words(self) -> int:
        text = "\n".join("".join(b.itertext()) for b in self.blocks)
        return len(text.split()) + len(_CJK.findall(text)) // 2  # Japanese and Chinese have no spaces to count by


# -- links --------------------------------------------------------------------------------------
def links_in(text: str) -> list[str]:
    """The web addresses in what somebody pasted, each once and in order."""
    found: dict[str, str] = {}
    words = [_unwrapped(w) for w in str(text)[:200_000].split()]
    only = all(_LINK.match(w) for w in words if w)
    for word in words:
        # In a sentence, "main.py" is hardly ever an address. In a list of addresses it is.
        if not _LINK.match(word) or not (only or "/" in word or word.lower().startswith("www.")):
            continue
        url = word if re.match(r"https?://", word, re.I) else f"https://{word}"
        try:
            if urllib.parse.urlsplit(url).hostname:
                url = tidy(url)
                found.setdefault(same_page(url), url)
        except ValueError:
            pass
    return list(found.values())


def _unwrapped(word: str) -> str:
    """An address without the brackets, quotes and full stop that the sentence put around it."""
    word = word[m.start(1):] if (m := re.match(r"\[?[^:/?#]*\]?\((https?://)", word, re.I)) else word  # [words](address)
    word = word.lstrip("<([{\"',\u201c\u2018\u300c\uff08")
    while word:
        end = word[-1]
        if end in ".,;:!?>\"'\u201d\u2019\u300d\uff09\u3002\u3001" or (end in ")]}" and word.count(end) > word.count("([{"[")]}".index(end)])):
            word = word[:-1]
        else:
            break
    return word


def tidy(url: str) -> str:
    """The address without the parts that only follow people around, and safe to ask for."""
    p = urllib.parse.urlsplit(url)
    query = "&".join(q for q in p.query.split("&") if q and not _TRACKING.match(q.split("=")[0]))
    host = p.hostname.encode("idna").decode() if not p.hostname.isascii() else p.hostname
    host = f"[{host}]" if ":" in host else host
    quote = lambda t, safe: urllib.parse.quote(t, safe=safe + "%")  # noqa: E731 - what is already quoted stays as it is
    return urllib.parse.urlunsplit((p.scheme.lower(), host + (f":{p.port}" if p.port else ""), quote(p.path, "/:@!$&'()*+,;=~"), quote(query, "/?:@!$&'()*+,;=~[]"), ""))


def same_page(url: str) -> str:
    """What two addresses of one page have in common."""
    try:
        p = urllib.parse.urlsplit(tidy(url))
    except (ValueError, AttributeError):  # a book already in the library may carry any address at all
        return url
    return p.netloc.removeprefix("www.") + p.path.rstrip("/") + (f"?{p.query}" if p.query else "")


# -- fetching -----------------------------------------------------------------------------------
OWN_NETWORK = "That link is to this computer or its own network, so Quire didn't open it."


class _Patient(io.RawIOBase):
    """What a website sends, for so long and no longer. Each wait has its own limit, but a website could send a letter a minute."""

    def __init__(self, raw, seconds: float):
        self.raw, self.end = raw, time.monotonic() + seconds

    def readable(self):
        return True

    def readinto(self, buffer):
        if time.monotonic() > self.end:
            raise TimeoutError("too slow")
        return self.raw.readinto(buffer)

    def close(self):
        self.raw.close()
        super().close()


class _Answer(http.client.HTTPResponse):
    def __init__(self, sock, *args, **more):
        super().__init__(sock, *args, **more)
        self.fp = io.BufferedReader(_Patient(self.fp.detach(), 12 * (sock.gettimeout() or 25)))


class Page(Web):
    """Requests for one page and its pictures. Never to anything inside the person's own network."""

    answer, own = _Answer, OWN_NETWORK

    def __init__(self, url: str):
        super().__init__(url, gap=0)
        self.home = urllib.parse.urlsplit("//")  # no host is let off the check
        self.name = urllib.parse.urlsplit(url).hostname
        self.check = lambda: None  # raises when the person has pressed Stop

    def allow(self, url):
        try:
            super().allow(url)
            if not all(_public(a[4][0]) for a in socket.getaddrinfo(urllib.parse.urlsplit(url).hostname, None)):
                raise QuireError(OWN_NETWORK)
        except QuireError as e:
            if "private address" in str(e):
                raise QuireError(OWN_NETWORK) from e
            if "catalogue" in str(e):
                raise QuireError("That isn't a link to a web page.") from e
            raise
        except (OSError, ValueError) as e:  # such as a name with nothing between two of its dots
            raise QuireError("That isn't an address Quire can open. Check the link.") from e

    def get(self, url: str, limit: int, timeout: float = 25) -> tuple[bytes, str, str, str]:
        """(content, kind, charset, the address it came from in the end)"""
        try:
            with self.open(url, timeout) as r:
                parts, size = [], 0
                while size <= limit and (part := r.read(1 << 18)):
                    parts.append(part)
                    size += len(part)
                    self.check()
                if size > limit:
                    raise QuireError("That page is too large for Quire.")
                if r.length:
                    raise QuireError(f"The connection to {self.name} dropped. Try again.")
                data = _unpacked(b"".join(parts), r.headers.get("Content-Encoding") or "", limit)
                kind = r.headers.get_content_type()
                if not r.headers.get("Content-Type") and re.match(rb"(?:\xef\xbb\xbf)?\s*(?:<\?xml|<!--|<!doctype html|<html|<head)", data[:500], re.I):
                    kind = "text/html"
                return data, kind, r.headers.get_content_charset() or "", r.geturl()
        except QuireError as e:
            code = getattr(e.__cause__, "code", 0)
            if code in (401, 402, 403):
                raise QuireError(f"{self.name} wouldn't give Quire this page. It may need a sign-in, or not allow programs.") from e
            if code in (404, 410):
                raise QuireError(f"{self.name} says there's no page at that address.") from e
            if code:
                raise QuireError(f"{self.name} answered with an error ({code}). Try again later.") from e
            if isinstance(e.__cause__, (OSError, ValueError)) and str(e).startswith("None couldn't be reached"):
                raise QuireError(f"{self.name} couldn't be reached. Check the link and your internet connection.") from e
            if isinstance(e.__cause__, http.client.HTTPException):
                raise QuireError(f"The connection to {self.name} dropped. Try again.") from e
            raise
        except (OSError, http.client.HTTPException, zlib.error) as e:
            raise QuireError(f"The connection to {self.name} dropped. Try again.") from e


def _unpacked(data: bytes, how: str, limit: int) -> bytes:
    """Quire asks for pages as they are, but some websites only have them compressed."""
    how = how.strip().lower()
    if how in ("gzip", "x-gzip") and data[:2] == b"\x1f\x8b":
        pages = zlib.decompressobj(47)
        data = pages.decompress(data, limit + 1)
        if len(data) > limit:
            raise QuireError("That page is too large for Quire.")
    elif how not in ("", "identity", "gzip", "x-gzip"):
        raise QuireError("That website sent the page in a form Quire can't read.")
    return data


# What websites call an encoding, and the fuller one that browsers use for it.
_WIDER = {"iso-8859-1": "cp1252", "latin1": "cp1252", "latin-1": "cp1252", "us-ascii": "cp1252", "ascii": "cp1252", "iso-8859-9": "cp1254", "gb2312": "gb18030",
          "gbk": "gb18030", "shift_jis": "cp932", "shift-jis": "cp932", "sjis": "cp932", "x-sjis": "cp932", "windows-31j": "cp932", "euc-kr": "cp949",
          "ks_c_5601-1987": "cp949", "big5": "big5hkscs"}


def decoded(data: bytes, charset: str) -> bytes:
    """The page as UTF-8, going by what the website said it was."""
    charset = charset.strip().lower()
    if not charset:
        return data
    try:
        if charset.replace("-", "") == "utf8":
            data.decode("utf-8")  # if it isn't really, the opener has better ways to guess than putting in question marks
        text = data.decode(_WIDER.get(charset, charset), "replace")
    except (LookupError, UnicodeError):
        return data
    # Only what the page's start says of itself is looked at by whoever opens it.
    start = re.sub(r"(<meta[^<>]{0,300}?charset\s*=\s*[\"']?)[\w-]+", r"\1utf-8", text[:4000], flags=re.I)
    start = re.sub(r"(<\?xml[^<>]{0,100}?encoding\s*=\s*[\"'])[\w-]+", r"\1utf-8", start, flags=re.I)
    return (start + text[4000:]).encode("utf-8", "replace")


def fetch(url: str, folder: Path, progress=lambda f: None) -> tuple[Path, Article | None, str]:
    """(a file for the library, what was read from the page, something to tell the person). A link to a book gives that book."""
    page = Page(url)
    page.check = lambda: progress(.1)
    data, kind, charset, at = page.get(url, BOOK_BYTES)
    page.check = lambda: None  # pictures are fetched several at a time, and only this thread may say how far it is
    ending = KINDS.get(kind) or (Path(urllib.parse.urlsplit(at).path).suffix[1:].lower() if kind == "application/octet-stream" else "")
    if ending in set(KINDS.values()) and ending != "txt":
        dest = folder / f"book.{ending}"
        dest.write_bytes(data)
        return dest, None, ""
    if len(data) > PAGE_BYTES:
        raise QuireError("That page is too large for Quire.")
    if kind == "text/plain":
        data = decoded(data, charset) if charset else decode_text(data).encode()
        body = "".join(f"<p>{_escape(p)}</p>" for p in re.split(r"\n\s*\n", data.decode("utf-8", "replace")) if p.strip())
        name = urllib.parse.unquote(Path(urllib.parse.urlsplit(at).path).stem) or page.name
        data, charset = f"<html><head><title>{_escape(name)}</title></head><body><article>{body}</article></body></html>".encode(), ""
    elif kind not in ("text/html", "application/xhtml+xml"):
        raise QuireError("That link isn't to a web page or a book.")
    progress(.2)
    a = read(decoded(data, charset), at)
    a.url = tidy(at)  # a shortened link may stop working one day, and says nothing about where it goes
    if a.words < SHORTEST:
        raise QuireError("Quire couldn't find an article on that page. It may need a sign-in, or only show its words in a browser.")
    b, missing = _build(a, page, progress)
    dest = folder / "article.epub"
    b.save(dest)
    said = ["The page says the full text is for subscribers, so this may be only the start"] if a.part else []
    if missing:
        said.append(f"{missing} picture{'s' if missing > 1 else ''} couldn't be used")
    return dest, a, ". ".join(said)


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# -- what the page is ---------------------------------------------------------------------------
def read(data: bytes, url: str) -> Article:
    root = parse_html(data)
    for el in root.iter():
        if isinstance(el.tag, str) and not re.fullmatch(r"[a-z][a-z0-9-]*", el.tag):
            name = local(el).lower()  # some pages are strict XHTML, whose names come with an address in front
            el.tag = name if re.fullmatch(r"[a-z][a-z0-9_.-]*", name) else "span"
    a = Article(url)
    said, facts = _metas(root), _facts(root, url)
    base = root.find(".//base[@href]")
    at = (_absolute(url, base.get("href")) if base is not None else "") or url
    host = (urllib.parse.urlsplit(url).hostname or "").removeprefix("www.")
    heads = [e for e in root.iter("h1") if _words(e)]
    whole = _words(root.find(".//title")) if root.find(".//title") is not None else ""
    a.site = said.get("og:site_name") or said.get("application-name") or ""
    a.title, suffix = _title([_string(facts.get("headline")), said.get("og:title"), said.get("citation_title")], whole, heads, a.site, host)
    led = re.match(r"[Bb]y\s+(?=[^\W\d_a-z])", suffix)  # "Title - by Ada Quill"
    a.site = _line(a.site or (suffix if not led else "") or host, 80)
    a.description = _line(said.get("og:description") or said.get("description") or _string(facts.get("description")), 1000)
    if len(re.findall(r"\w", a.description)) < 3:
        a.description = ""
    a.authors = _authors(root, facts, said, a, host) or ([suffix[led.end():]] if led else [a.site])
    a.date = _date(root, facts, said, a)
    a.tags = _tags(facts, said)
    a.picture = _absolute(at, said.get("og:image") or said.get("twitter:image") or _picture(facts.get("image")))
    a.part = str(facts.get("isAccessibleForFree", "")).lower() == "false"
    declared = root.get("lang") or root.get("{http://www.w3.org/XML/1998/namespace}lang") or said.get("og:locale") or ""
    if (body := root.find(".//body")) is None:  # it may be left out, and then the parser puts its parts in the head
        body = root if (body := root.find("head")) is None else body
        body.tag = "body"
    good = _weigh(body)
    _strip(body, good, fold(a.title))
    good = _weigh(body)
    a.blocks = _tidied(_Reader(body, at, url).blocks(_story(body, good, fold(a.title))), a)
    a.language, a.rtl = _language(declared, a)
    return a


def _language(declared: str, a: Article) -> tuple[str, bool]:
    """(the language, whether it runs from right to left). A template often says English whatever is written in it."""
    given = language_tag(declared)
    given = given if re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{1,8})*", given) else ""
    main, text = given[:3].split("-")[0].lower(), a.title
    for b in a.blocks:
        text += "".join(b.itertext())
        if len(text) > 20_000:
            break
    letters = sum(map(str.isalpha, text)) or 1
    share = lambda some: len(re.findall(f"[{some}]", text)) / letters  # noqa: E731
    right = share("\u0590-\u05ff") + share("\u0600-\u08ff\ufb50-\ufefc") > .4
    for some, enough, first, others in (("\u3040-\u30ff", .2, "ja", ()), ("\uac00-\ud7af", .3, "ko", ()), ("\u3400-\u9fff", .4, "zh", ("ja", "yue", "wuu", "lzh")),
                                        ("\u0590-\u05ff", .4, "he", ("yi", "lad")), ("\u0600-\u08ff\ufb50-\ufefc", .4, "ar", ("fa", "ur", "ps", "ckb", "ku", "sd", "ug", "pnb"))):
        if share(some) > enough:
            return (given if main in (first, *others) else first), right
    return given, right


def _metas(root) -> dict[str, str]:
    found: dict[str, str] = {}
    for m in root.iter("meta"):
        name, value = (m.get("property") or m.get("name") or m.get("itemprop") or "").strip().lower(), (m.get("content") or "").strip()
        if name and value:
            if name in ("article:tag", "citation_author"):
                found[name] = f"{found[name]}\n{value}" if name in found else value
            else:
                found.setdefault(name, value)
    return found


def _facts(root, url: str) -> dict:
    """What the page tells search engines about its article."""
    things: list[dict] = []
    for s in root.iter("script"):
        if (s.get("type") or "").lower() != "application/ld+json" or not s.text:
            continue
        try:
            todo = [json.loads(s.text, strict=False)]
        except (ValueError, RecursionError):
            continue
        while todo and len(things) < 500:
            x = todo.pop(0)
            if isinstance(x, list):
                todo += x[:200]
            elif isinstance(x, dict):
                things.append(x)
                todo += [v for v in x.values() if isinstance(v, (list, dict))]
    kinds = lambda x: [k for k in (x["@type"] if isinstance(x.get("@type"), list) else [x.get("@type")]) if isinstance(k, str)]  # noqa: E731
    articles = [x for x in things if any(k.endswith("Article") or k in ("BlogPosting", "Report") for k in kinds(x))]
    article = next((x for x in articles if _is_page(x, url)), None)
    if article is None:  # one that names another page is about that page
        article = next((x for x in articles if not _pages(x)), None)
    if article is None and len(articles) == 1 and fold(html.unescape(_string(articles[0].get("headline")))) in fold("".join(root.itertext("title", "h1"))):
        article = articles[0]
    found = dict(article or next((x for x in things if "WebPage" in kinds(x) and x.get("author")), {}))
    # An author is often only a pointer to a fuller entry elsewhere in the same facts.
    known = {x["@id"]: x for x in things if isinstance(x.get("@id"), str) and x.get("name")}
    given = found.get("author")
    found["author"] = [known.get(x.get("@id"), x) if isinstance(x, dict) and not x.get("name") and isinstance(x.get("@id"), str) else x
                       for x in (given if isinstance(given, list) else [given])]
    return found


def _pages(thing: dict) -> list[str]:
    """The addresses an article gives for itself."""
    where = [thing.get("url"), thing.get("@id"), thing.get("mainEntityOfPage")]
    where = [w.get("@id") or w.get("url") if isinstance(w, dict) else w for w in where]
    return [w for w in where if isinstance(w, str) and re.match(r"https?://", w)]


def _is_page(thing: dict, url: str) -> bool:
    return any(same_page(w) == same_page(url) for w in _pages(thing))


def _string(value) -> str:
    return html.unescape(value) if isinstance(value, str) else ""  # written for a program, often with &amp; left in


def _line(text: str, limit: int = 300) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rsplit(" ", 1)[0] + "\u2026"


def _words(el) -> str:
    return _line("".join(t for t in el.itertext()), 300) if el is not None else ""


def _title(given: list, whole: str, heads: list, site: str, host: str) -> tuple[str, str]:
    """(the title, the website's name if it was stuck on the end). Most pages write "Title | Website"."""
    squeeze = lambda t: re.sub(r"\W", "", fold(t))  # noqa: E731
    label = squeeze(host.rsplit(".", 1)[0])
    ours = lambda t: bool(squeeze(t)) and (squeeze(t) in (squeeze(site), squeeze(host)) or (len(squeeze(t)) > 3 and squeeze(t) in label))  # noqa: E731
    # The website's own name is often a heading too, and then it leads to the front page.
    home = lambda h: any(re.fullmatch(r"(?:https?://[^/?#]+)?/?", (k.get("href") or "#").strip()) for k in [*h.iter("a"), *h.iterancestors("a")])  # noqa: E731
    names = [n for h in heads if not ours(n := _words(h)) and not home(h)]
    given = [_line(g) for g in given if isinstance(g, str) and g.strip()]
    whole = _line(whole)
    cut = None
    for g in [*given, whole]:
        for n in names:
            if fold(g) == fold(n) or (g[-1:] == "\u2026" or g[-3:] == "...") and len(g) > 20 and fold(n).startswith(fold(g.rstrip(".\u2026 "))):
                cut = n, ""
            elif len(n) > 2 and fold(g).startswith(fold(n)) and (m := re.match(_SEPARATOR, g[len(n):])):
                cut = n, g[len(n) + m.end():]
            elif len(n) > 2 and g == whole and not given and fold(g).endswith(fold(n)) and (m := re.search(_SEPARATOR + "$", g[:-len(n)])):
                cut = n, g[:m.start()]
            elif n != g and g == whole and not given and len(names) == 1 and g.endswith(f" {n}"):  # often the author's name before the title
                return n, ""
            if cut:
                break
        if cut:
            break
    if cut:
        # The page's own <title> knows the website's name even when the title came from elsewhere.
        rest = cut[1] or (whole[len(cut[0]):] if fold(whole).startswith(fold(cut[0])) else "")
        rest = re.sub(rf"^{_SEPARATOR}", "", rest)
        return cut[0], rest if len(rest) < min(40, len(whole)) else ""
    for g in [*given, whole]:
        parts = re.split(_SEPARATOR, g)
        if len(parts) > 1 and ours(parts[-1]):
            return re.sub(_SEPARATOR + "$", "", g[:g.rindex(parts[-1])]), parts[-1]
        if len(parts) > 1 and ours(parts[0]):
            return re.sub("^" + _SEPARATOR, "", g[len(parts[0]):]), parts[0]
    return next(filter(None, [*given, "" if ours(whole) else whole, *names, whole, host])), ""


def _elsewhere(el) -> bool:
    """Whether this is about something other than the page: a comment, or a list of other articles."""
    for p in [el, *el.iterancestors()]:
        name = local(p)
        if name in ("nav", "aside", "blockquote") or (name == "footer" and next(p.iterancestors("article", "main"), None) is None):
            return True
        if name not in ("body", "html", "main") and _ELSEWHERE.search(_names(p)):
            return True
    return False


def _authors(root, facts: dict, said: dict, a: Article, host: str) -> list[str]:
    def names(value):
        for v in value if isinstance(value, list) else [value]:
            whole = isinstance(v, dict) and "Organization" in str(v.get("@type"))  # "Food and Wine" is one of these, not two people
            v = v.get("name") if isinstance(v, dict) else v
            for n in v if isinstance(v, list) else [v]:
                if isinstance(n, str):
                    yield from [n] if whole else people(n)

    def people(text):
        text = _JOB.sub("", re.sub(r"^\s*(?:written |posted )?by:?\s+", "", _string(text), flags=re.I))
        some = split_authors(text)
        return some if all(" " in p for p in some) or len(some) < 2 else [text]

    def person(value):
        return any(isinstance(v, dict) and v.get("@type") == "Person" for v in (value if isinstance(value, list) else [value]))

    def fit(found):
        clean = dict.fromkeys(_line(n.strip(" ,;|"), 80) for n in found)
        handle = lambda n: re.search(r"https?:|@|^www\.|/|\.com\b", n) or (" " not in n and re.search(r"[\d_]", n))  # noqa: E731
        return [n for n in clean if n and not handle(n) and not _NOBODY.fullmatch(n)][:8]

    def shown():
        """Who it says on the page itself."""
        for el in root.iter():
            if not isinstance(el.tag, str) or local(el) in SKIP:
                continue
            sure = "author" in (el.get("rel") or "").lower().split() or (el.get("itemprop") or "") == "author"
            if not (sure or re.search(r"(?:^| )(?:byline|by line|authors?)(?: |$)", _names(el))) or _elsewhere(el) or (
                    re.search(r"(?:^| )(?:image|img|avatar|photo|picture|bio|description|links?|social|count|date)(?: |$)", _names(el))):
                continue
            inner = next((x for x in el.iter() if x is not el and ((x.get("rel") or "") == "author" or (x.get("itemprop") or "") == "name")), None)
            text = _words(inner if inner is not None and _words(inner) else el)
            led = re.match(r"(?:written |posted |words )?by:?\s+", text, re.I)
            text = text[led.end() if led else 0:]
            text = re.split(r"\s*[|\u00b7\u2022\u2013\u2014]|\s+(?:on|in|for|published|updated|posted)\s|,?\s*\d", text, maxsplit=1, flags=re.I)[0].strip()
            if not 2 < len(text) < 60 or len(text.split()) > 6:
                continue
            if sure or led or re.fullmatch(rf"{_NAME_PART}(?:,? {_NAME_PART}){{1,5}}", text):
                yield from people(text)
                return
    cited = [n for one in (said.get("citation_author") or "").split("\n") for n in split_authors(one)]
    dc = [n for one in (said.get("dc.creator") or "").split("\n") for n in split_authors(one)]
    ours = {fold(a.site), fold(host), ""}
    weak: list[str] = []
    for source in (lambda: names(facts.get("author")), lambda: cited, lambda: people(said.get("author")), lambda: people(said.get("article:author")), lambda: dc, shown,
                   lambda: [m[1].rstrip(".")] if (m := _BY.search(a.description)) else []):
        found = fit(source())
        if found and (not all(fold(n) in ours for n in found) or (not weak and person(facts.get("author")))):
            return found
        weak = weak or found
    return weak


def _date(root, facts: dict, said: dict, a: Article) -> str:
    for value in (facts.get("datePublished"), *map(said.get, ("article:published_time", "citation_publication_date", "citation_online_date", "citation_date", "datepublished",
                  "dc.date.issued", "dcterms.issued", "date", "dc.date", "pubdate", "parsely-pub-date"))):
        if isinstance(value, str) and (day := _day(value) or (value.strip() if re.fullmatch(r"\s*(?:19|20)\d\d\s*", value) else "")):
            return day
    marked = []
    for t in root.iter("time"):
        about = f"{_names(t)} {_names(t.getparent())} {t.get('itemprop') or ''}"
        box = next((p for p in t.iterancestors() if local(p) in BLOCKS), t)
        if not (day := _day(t.get("datetime") or _words(t))) or _LATER.search(about) or _elsewhere(t) or _LATER.search(_words(t.getparent())[:60]):
            continue
        # In a sentence, it is the date of what the sentence is about.
        prior = t.getprevious()
        beside = (t.tail or "") + ((prior.tail if prior is not None else t.getparent().text) or "")
        if len(" ".join(beside.split())) < 60 and (local(box) not in ("p", "li", "dd", "td") or len(_words(box)) - len(_words(t)) < 100):
            marked.append(("datePublished" not in about and t.get("pubdate") is None and "publish" not in about, day))
    if marked:
        return min(marked, key=lambda m: m[0])[1]
    # Failing that, a date standing on its own near the title.
    seen, before, after = 0, "", False
    title = [h for h in root.iter("h1", "h2") if fold(_words(h)) == fold(a.title)][:1]
    for el in root.iter():
        if not isinstance(el.tag, str) or local(el) in SKIP | {"option", "button"}:
            continue
        if title and el is title[0]:
            after, seen = True, 0
        prior = el.getprevious()
        for text in (el.text, el.tail):
            text = " ".join((text or "").split())
            if 5 < len(text) < 60 and (day := _day_alone(text)) and not _elsewhere(el) and not (prior is not None and _LATER.search(_words(prior)[-30:])):
                if after or not title:
                    return day
                # Above the title it could also be today's date, as newspapers have.
                before = day if day != date.today().isoformat() and seen < 1500 else before
            seen += len(text)
        if seen > 1500 and (after or not title):
            break
    return before


def _day_alone(text: str) -> str:
    """The date, if the text says when something was published and nothing else."""
    text = _LATER.split(text)[0]
    for pattern in (_YEAR_FIRST, _DAY_FIRST, _MONTH_FIRST, _MONTH_ONLY):
        if m := pattern.search(text):
            left = f"{text[:m.start()]} {text[m.end():]}".strip()
            left = re.sub(r"^by [^\d|]{2,50}?(?:[,|\u00b7\u2022\u2013\u2014-]|\bon\b|$)", "", left, flags=re.I)
            return _day(m[0]) if _WITH_DATE.match(left) else ""
    return ""


def _day(text: str) -> str:
    """A date as 2026-11-26, from however it was written. Days such as 03/04/2026 are left alone: they mean two things."""
    if m := _YEAR_FIRST.search(text):
        y, mo, d = int(m[1]), int(m[2] or m[4]), m[3] or m[5]
    elif m := _DAY_FIRST.search(text):
        y, mo, d = int(m[3]), _MONTHS[m[2][:3].lower()], m[1]
    elif m := _MONTH_FIRST.search(text):
        y, mo, d = int(m[3]), _MONTHS[m[1][:3].lower()], m[2]
    elif m := _MONTH_ONLY.search(text):
        y, mo, d = int(m[2]), _MONTHS[m[1][:3].lower()], None
    else:
        return ""
    try:
        if date(y, mo, int(d or 1)) > date.today() + timedelta(1):
            return ""  # nothing was published in the future
    except ValueError:
        return ""
    return f"{y}-{mo:02d}" + (f"-{int(d):02d}" if d else "")


def _tags(facts: dict, said: dict) -> list[str]:
    given = facts.get("keywords") or said.get("article:tag") or ""
    given = [_string(g) for g in given] if isinstance(given, list) else re.split(r"[,\n]", _string(given))
    tags = dict.fromkeys(_line(t, 40) for t in given if 1 < len(t.strip()) <= 40 and ":" not in t)
    return list(tags)[:5] if len(tags) <= 12 else []  # a longer list is for search engines


def _picture(value) -> str:
    value = value[0] if isinstance(value, list) and value else value
    return _string(value.get("url") if isinstance(value, dict) else value)


def _absolute(base: str, ref: str) -> str:
    try:
        url = urllib.parse.urljoin(base, (ref or "").strip())
        return url if ref and urllib.parse.urlsplit(url).scheme in ("http", "https") else ""
    except ValueError:
        return ""


# -- finding the article in the page ------------------------------------------------------------
def _names(el, *which) -> str:
    """An element's class and id as separate lower-case words. Made-up ones such as mwAdI aren't words."""
    text = " ".join(el.get(k) or "" for k in which or ("class", "id"))
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"(?<=[a-z]{3})(?=[A-Z][a-z]{2})", " ", text).lower()).strip()


def _weigh(body) -> dict:
    """How much running text there is inside each element. Links and very short pieces don't count."""
    own: dict = {}
    home = {body: (body, False)}  # the block that each element's words belong to, and whether they are a link
    everything = [el for el in body.iter() if isinstance(el.tag, str)]
    for el in everything:
        name = local(el)
        if el is not body:
            block, linked = home.get(el.getparent(), (body, False))
            home[el] = block, linked = (block, linked or name == "a") if name not in BLOCKS else (el, False)
        else:
            block, linked = home[el]
        if name in SKIP:
            continue
        for text, link in ((el.text, linked), *((c.tail, linked) for c in el)):
            if text and not link and (n := len(" ".join(text.split()))):
                own[block] = own.get(block, 0) + n + len(_CJK.findall(text))  # which say as much in half the letters
    good: dict = {}
    for el in reversed(everything):
        n = own.get(el, 0)
        if n >= 60 or local(el) in ("pre", "li"):
            good[el] = good.get(el, 0) + n
        if good.get(el) and el is not body:
            up = el.getparent()
            good[up] = good.get(up, 0) + good[el]
    return good


def _strip(body, good: dict, title: str) -> None:
    """Take out menus, comments, adverts and whatever the page hides, unless most of its text is in there."""
    total = good.get(body, 0) or 1
    for el in list(body.iter()):  # a long discussion can outweigh a short article
        if isinstance(el.tag, str) and el.getparent() is not None and _DISCUSSION.search(_names(el)) and (
                el is not body and local(el) not in ("article", "main") and total - good.get(el, 0) >= 300) and not _own_part(el):
            total -= good.get(el, 0)
            _drop(el)
    total = max(total, 1)
    for el in list(body.iter()):
        if not isinstance(el.tag, str) or el is body or el.getparent() is None:
            continue
        name, share = local(el), good.get(el, 0) / total
        if name in SKIP - {"annotation", "annotation-xml"} or (name == "button" and next(el.iterancestors(*HEADINGS, "summary"), None) is None):
            _drop(el)
            continue
        names = _names(el)
        if name in AROUND:
            if share < .3 and not (name == "footer" and _NOTES.search(names)):
                _drop(el)
            continue
        hidden = el.get("hidden") is not None or el.get("aria-hidden") == "true" or re.search(r"display\s*:\s*none", el.get("style") or "", re.I)
        role = (el.get("role") or "").lower()
        if hidden and share < .5 and (el in good or next(el.iter("img"), None) is None):
            _drop(el)
        elif share < .3 and ((name == "header" and share < .1 and not _starts_part(el, title)) or role in ("navigation", "banner", "contentinfo", "complementary", "search",
                             "dialog", "menu") or (name not in ("article", "main", "p", "pre", "code", *HEADINGS) and
                             (_JUNK.search(names) or (good.get(el, 0) < 300 and _LINKS.search(names))) and not _own_part(el))):
            _drop(el)


def _own_part(el) -> bool:
    """Whether a name like "related work" or "comment" was given to a part of the article itself."""
    if next(el.iterancestors("pre", "code"), None) is not None:
        return True  # a program's comments
    if _JUNK.search(cls := _names(el, "class")) or _LINKS.search(cls):
        return False
    head = next(el.iter(*HEADINGS), None)  # many programs name each part after its heading
    text = " ".join(re.findall(r"[a-z]+", fold(_words(head)))) if head is not None else ""
    ident = " ".join(re.findall(r"[a-z]+", _names(el, "id")))
    return bool(text) and not _JUNK_HEADS.match(text) and (ident.endswith(text) or (text.startswith(ident) and len(ident) > .6 * min(len(text), 40)))


def _starts_part(header, title: str) -> bool:
    """Whether a <header> holds the heading of one part of the article, rather than the page's title."""
    heads = [_words(h) for h in header.iter(*HEADINGS)]
    return bool(heads) and next(header.iter("h1"), None) is None and fold(heads[0]) != title and next(header.iterancestors("section", "article"), None) is not None


def _drop(el) -> None:
    parent, tail, before = el.getparent(), el.tail, el.getprevious()
    if tail:
        if before is not None:
            before.tail = (before.tail or "") + tail
        else:
            parent.text = (parent.text or "") + tail
    parent.remove(el)


def _story(body, good: dict, title: str):
    """The element that holds the article: one that says it does, or else the smallest with nearly all the text."""
    total = good.get(body, 0)
    if not total:
        return body
    # Several articles on one page: the one with the page's title.
    several = [el for el in body.iter("article") if good.get(el, 0) >= 300 and next(el.iterancestors("article"), None) is None]
    if len(several) > 1 and not any(good[el] >= .6 * total for el in several):
        titled = [el for el in several if any(fold(_words(h)) == title for h in el.iter("h1", "h2", "h3"))]
        if len(titled) == 1:
            return titled[0]
    says = lambda el: local(el) == "article" or el.get("itemprop") == "articleBody" or _BODY.search(_names(el))  # noqa: E731
    marked = [el for el in good if good[el] >= .5 * total and says(el)]
    if marked:
        at = min(marked, key=lambda el: (good[el], -len(list(el.iterancestors()))))
        for wider in at.iterancestors():
            if wider in marked and good[at] < .75 * good[wider]:
                at = wider  # what the inner one leaves out is too much to be a line about the author
        # An article cut in pieces, with an advert between them.
        whole = next(at.iterancestors("article"), body)
        kin = lambda el: (local(el), _names(el, "class"), local(el.getparent()), _names(el.getparent(), "class")) if el is not body else ()  # noqa: E731
        alike = [el for el in good if el is not at and kin(el) == kin(at) and not (el.get("id") and at.get("id"))]
        alike = alike if at.get("class") and local(at) != "article" else []
        for wider in at.iterancestors():
            if any(wider in el.iterancestors() for el in alike if at not in el.iterancestors() and el not in at.iterancestors()):
                at = wider
            if wider is whole or wider is body:
                break
        return at
    at = body
    while True:
        inner = max((c for c in at if isinstance(c.tag, str)), key=lambda c: good.get(c, 0), default=None)
        if inner is None or good.get(inner, 0) < .9 * total or local(inner) not in _HOLDERS:
            return at
        beside = [c for c in at if c is not inner and isinstance(c.tag, str)]
        if any(c in good and local(c) in ("p", "ul", "ol", "blockquote", "pre", "figure", "table") for c in beside) or (
                good[at] - good[inner] - sum(good.get(c, 0) for c in beside) > 0):
            return at  # a first paragraph can stand outside the box that has the rest
        at = inner


_HOLDERS = BLOCKS - {"p", "li", "ul", "ol", "dl", "blockquote", "pre", *HEADINGS} | {"font", "span"}


# -- its words, as plain paragraphs -------------------------------------------------------------
class _Reader:
    """Turns part of a page into a flat list of paragraphs, headings, lists, quotes and pictures."""

    def __init__(self, body, base: str, url: str):
        self.base, self.page = base, same_page(url)
        self.blocky, self.worded, self.pictured = set(), set(), set()  # what has blocks, words or pictures inside
        self.everything = [el for el in body.iter() if isinstance(el.tag, str)]  # also keeps them alive, so that the sets above hold
        for el in reversed(self.everything):
            up, name = el.getparent(), local(el)
            if name in BLOCKS or el in self.blocky:
                self.blocky.add(up)
            if (el.text or "").strip() and name not in SKIP:
                self.worded.add(el)
            if el in self.worded or (el.tail or "").strip():
                self.worded.add(up)
            if name == "img":
                self.pictured.add(el)
            if el in self.pictured:
                self.pictured.add(up)

    def blocks(self, el, depth: int = 0) -> list:
        out: list = []
        tree = _Tree()
        para = None

        def close():
            nonlocal para
            tree.flush()
            if para is not None:
                while (last := _last(para)) is not None and last.tag == "br" and not (last.tail or "").strip():
                    para.remove(last)
                if len(para) or (para.text or "").strip():
                    out.append(para)
            para = None

        def text(t):
            nonlocal para
            if t and (para is not None or t.strip()):
                if para is None:
                    para, t = etree.Element("p"), t.lstrip()
                tree.text(para, t)

        def one(child, depth):
            nonlocal para
            name = local(child) if isinstance(child.tag, str) else ""
            if not name or name in SKIP:
                return
            if name == "br":
                if para is not None:
                    tree.flush()
                    if (last := _last(para)) is not None and last.tag == "br" and not (last.tail or "").strip():
                        close()  # two in a row end a paragraph
                    else:
                        tree.add(para, "br")
            elif name == "img":
                if spoken := _drawn_letter(child):
                    text(spoken)
                    return
                pic = self.image(child)
                if pic is None:
                    return
                tree.flush()
                if para is not None and _small(child) and (len(para) or (para.text or "").strip()):
                    para.append(pic)
                    return
                close()
                if out and [i.get("src") for i in out[-1].iter("img")] == [pic.get("src")]:
                    return  # a picture that is there twice, for old browsers
                box = etree.Element("div", {"class": "pic"})
                box.append(pic)
                out.append(box)
            elif name == "noscript":
                self.plain(child, out, close, one, text, depth)
            elif name == "math":
                text(_formula(child))
            elif name in BLOCKS:
                if child in self.worded or child in self.pictured or name == "hr":
                    close()
                    out.extend(self.block(child, name, depth + 1))
                elif child.get("id") and para is None:
                    out.append(etree.Element("p", id=child.get("id")))
            elif depth > DEEPEST:
                text(" ".join(_spoken(child).split()) + " ")
            elif child in self.blocky or (child in self.pictured and child not in self.worded):
                close()
                inner = self.blocks(child, depth + 1)
                if name == "a" and (ref := self.link(child.get("href") or "")):
                    for b in inner:
                        _link_all(b, ref)
                out.extend(inner)
            elif name in KEPT:
                if para is None:
                    if child not in self.worded and not child.get("id"):
                        return
                    para = etree.Element("p")
                self.inline(child, name, para, tree, depth + 1, False)
            else:
                around = self.around(child, name)
                text(around[0])
                text(child.text)
                for c in child:
                    one(c, depth + 1)
                    text(c.tail)
                text(around[1])
        if depth > DEEPEST:
            return [_para("p", " ".join(_spoken(el).split()))]
        text(el.text)
        for child in el:
            one(child, depth)
            text(child.tail)
        close()
        # An empty block only matters for the links that lead to it.
        kept: list = []
        for b in out:
            if kept and kept[-1].tag == "p" and not len(kept[-1]) and not kept[-1].text:
                empty = kept.pop()
                if not b.get("id"):
                    b.set("id", empty.get("id"))
            kept.append(b)
        return [b for b in kept if b.tag != "p" or len(b) or (b.text or "").strip()]

    def plain(self, child, out, close, one, text, depth):
        """What a page has for browsers without programs: often the real picture behind one that loads later."""
        if child in self.pictured:
            before = child.getprevious()
            shown = next(before.iter("img"), None) if before is not None and not (before.tail or "").strip() else None
            if shown is not None and any(self.image(i) is not None for i in child.iter("img")) and (pic := self.image(shown)) is not None:
                close()
                if out and out[-1].get("class") == "pic" and out[-1][0].get("src") == pic.get("src"):
                    out.pop()
        elif re.search(r"javascript|java script|browser", _words(child), re.I):
            return
        text(child.text)
        for c in child:
            one(c, depth + 1)
            text(c.tail)

    @staticmethod
    def around(el, name: str) -> tuple[str, str]:
        """What to put on either side of words that a page shows elsewhere: in the margin, or above a letter."""
        if name == "rt" and next(el.getparent().iter("rp"), None) is None:
            return "(", ")"
        if name == "span" and re.search(r"(?:^| )(?:sidenote|marginnote|margin note|side note)(?: |$)", _names(el)):
            return " (", ") "
        return "", ""

    def inline(self, el, name: str, into, tree: _Tree, depth: int, linked: bool) -> None:
        """Add a copy of a link, italics and the like, with only plain things inside."""
        if el not in self.worded and el not in self.pictured and not el.get("id") and not el.get("name"):
            tree.text(into, " " if "".join(el.itertext()) else "")
            return
        new = etree.Element(AS.get(name, name))
        if name == "a" and (ref := self.link(el.get("href") or "")):
            new.set("href", ref)
        if ident := el.get("id") or (name == "a" and el.get("name")):
            new.set("id", ident)
        tree.flush()
        into.append(new)
        self.inside(el, new, tree, depth, linked or name == "a")

    def inside(self, el, new, tree: _Tree, depth: int, linked: bool) -> None:
        tree.text(new, el.text)
        for c in el:
            name = local(c) if isinstance(c.tag, str) else ""
            if name == "br":
                tree.add(new, "br")
            elif name == "img":
                if spoken := _drawn_letter(c):
                    tree.text(new, spoken)
                elif (pic := self.image(c)) is not None:
                    tree.flush()
                    new.append(pic)
            elif name == "math":
                tree.text(new, _formula(c))
            elif not name or name in SKIP:
                pass
            elif depth > DEEPEST:
                tree.text(new, _spoken(c))
            elif name in KEPT and not (name == "a" and linked):
                self.inline(c, name, new, tree, depth + 1, linked)
            else:
                around = self.around(c, name)
                tree.text(new, around[0])
                self.inside(c, new, tree, depth + 1, linked)
                tree.text(new, around[1])
            tree.text(new, c.tail)

    def link(self, ref: str) -> str:
        ref = ref.strip()
        if ref.startswith("#"):
            return ref if len(ref) > 1 else ""
        ref = _absolute(self.base, ref)
        here, _, part = ref.partition("#")
        return f"#{part}" if part and same_page(here) == self.page else ref

    def block(self, el, name: str, depth: int) -> list:
        names = _names(el)
        ident = {"id": el.get("id")} if el.get("id") else {}
        if name in ("p", "div", "aside", "section") and _ASIDE.search(names) and 0 < len(_words(el)) < 200 and not re.search(r"foot|end", names):
            inner = self.blocks(el, depth)
            if all(b.tag == "p" for b in inner):
                for b in inner:
                    b.set("class", "aside")
            return _named(inner, ident)
        if name in HEADINGS:
            if el in self.worded and el not in self.blocky or len(_words(el)) < 200:
                for mark in list(el.iter("a")):  # a little sign that links to the heading itself
                    if (mark.get("href") or "").find("#") >= 0 and re.fullmatch(r"\W*(?:link|permalink|anchor)?\W*", _words(mark), re.I):
                        if mark.get("id") and not ident:
                            ident = {"id": mark.get("id")}
                        _drop(mark)
                if text := " ".join(_spoken(el).split()).rstrip("\u00b6").strip():
                    return [_para("h2" if name == "h1" else name, text, **ident)]
            return _named(self.blocks(el, depth), ident)
        if name == "pre":
            text = _as_typed(el)
            return [_para("pre", text, **ident)] if text.strip() else []
        if name in ("ul", "ol", "dl"):
            return self.list(el, name, depth, ident)
        if name in ("blockquote", "figure", "figcaption"):
            inner = self.blocks(el, depth)
            if name == "figure" and not any(next(b.iter("img", "pre", "table", "blockquote"), None) is not None for b in inner):
                # Its picture or film couldn't be kept, so neither is what is said about it. With only a link, it leads to another article.
                return [b for b in inner if b.tag != "figcaption" and not _only_links(b)]
            new = etree.Element(name, ident)
            _fill(new, inner)
            return [new] if len(new) or _words(new) else []
        if name == "table":
            return self.table(el, depth, ident)
        return _named(self.blocks(el, depth), ident)

    def list(self, el, name: str, depth: int, ident: dict) -> list:
        new = etree.Element(name, ident)
        if name == "ol" and re.fullmatch(r"\d{1,6}", el.get("start") or ""):
            new.set("start", el.get("start"))
        items = [x for c in el if isinstance(c.tag, str) for x in (c if name == "dl" and local(c) == "div" else [c]) if isinstance(x.tag, str)]
        loose = "dd" if name == "dl" else "li"
        if (el.text or "").strip():
            etree.SubElement(new, loose).text = " ".join(el.text.split())
        for item in items:
            kind = local(item)
            if kind in SKIP:
                continue
            inner = self.blocks(item, depth) if kind in ("li", "dt", "dd") else self.block(item, kind, depth) if kind in BLOCKS else self.wrapped(item, depth)
            if inner and kind not in ("li", "dt", "dd") and len(new) and inner[0].tag in ("ul", "ol"):
                new[-1].extend(inner)  # a list inside a list, but not inside one of its items
            elif inner:
                _fill(etree.SubElement(new, kind if kind in ("li", "dt", "dd") else loose, {"id": item.get("id")} if item.get("id") else {}), inner)
            if (item.tail or "").strip():
                etree.SubElement(new, loose).text = " ".join(item.tail.split())
        return [new] if len(new) else []

    def wrapped(self, el, depth: int) -> list:
        """The blocks of an element that isn't one itself, with its link or italics."""
        if el in self.blocky or el in self.pictured or local(el) not in KEPT:
            return self.blocks(el, depth)
        para, tree = etree.Element("p"), _Tree()
        self.inline(el, local(el), para, tree, depth, False)
        tree.flush()
        return [para] if _words(para) else []

    def table(self, el, depth: int, ident: dict) -> list:
        rows = [r for r in el.iter("tr") if next(r.iterancestors("table"), None) is el]
        cells = [[c for c in r if isinstance(c.tag, str) and local(c) in ("td", "th") and not _GUTTER.search(_names(c))] for r in rows]
        title = next((c for c in el if isinstance(c.tag, str) and local(c) == "caption"), None)
        above = [_para("p", _words(title), **{"class": "plain"})] if title is not None and _words(title) else []
        if (el.get("role") == "presentation" or next(el.iterdescendants("table"), None) is not None or max(map(len, cells), default=0) < 2
                or any(len(" ".join(c.itertext())) > 1500 for r in cells for c in r)):  # it only lays the page out
            return above + [b for r in cells for c in r for b in _named(self.blocks(c, depth), {"id": c.get("id")} if c.get("id") else {})]
        new = etree.Element("table", ident)
        for r in cells:
            row = etree.SubElement(new, "tr")
            for c in r:
                cell = etree.SubElement(row, local(c), {k: c.get(k) for k in ("colspan", "rowspan") if re.fullmatch(r"[1-9]\d?", c.get(k) or "")})
                _fill(cell, self.blocks(c, depth))
        return above + [new]

    def image(self, img):
        return _image(img, self.base)


def _last(el):
    return next(el.iterchildren(reversed=True), None)


def _link_all(el, ref: str) -> None:
    """Make a link of a whole paragraph or heading, as some pages do with everything on a card."""
    if el.tag in ("p", *HEADINGS) and next(el.iter("a"), None) is None:
        link = etree.Element("a", href=ref)
        link.text, el.text = el.text, None
        link.extend(list(el))
        el.append(link)


def _only_links(el) -> bool:
    """Whether every word in a block belongs to a link."""
    linked = sum(len("".join("".join(a.itertext()).split())) for a in el.iter("a"))
    return linked > 0 and linked >= .95 * len("".join("".join(el.itertext()).split()))


def _named(blocks: list, ident: dict) -> list:
    if ident and blocks and not blocks[0].get("id"):
        blocks[0].set("id", ident["id"])
    return blocks


def _para(tag: str, text: str, **attributes):
    p = etree.Element(tag, attributes)
    p.text = text
    return p


def _spoken(el) -> str:
    """All the words inside, without programs and styles, and with a space where a line would end."""
    out: list[str] = []
    skipping = None
    for event, x in etree.iterwalk(el, events=("start", "end")):
        if skipping is None and isinstance(x.tag, str):
            if event == "start":
                if local(x) in SKIP:
                    skipping = x
                    continue
                out.append((" " if local(x) in BLOCKS or local(x) == "br" else "") + (x.text or ""))
            elif local(x) in BLOCKS:
                out.append(" ")
        if event == "end":
            if x is skipping:
                skipping = None
            if x is not el and skipping is None:
                out.append(x.tail or "")
    return "".join(out)


def _as_typed(el) -> str:
    """A program or poem with its lines as they were. Some pages give each line a box and no line end."""
    out: list[str] = []
    skipping = None
    for event, x in etree.iterwalk(el, events=("start", "end")):
        name = local(x)
        block = name in BLOCKS and x is not el
        if event == "start" and skipping is None:
            if name in SKIP or _GUTTER.search(_names(x)):
                skipping = x
                continue
            if name == "br" or (block and "".join(out[-1:])[-1:] not in ("", "\n")):
                out.append("\n")
            if x.text:
                out.append(x.text)
        elif event == "end":
            if skipping is None and block and name not in ("td", "th") and "".join(out[-1:])[-1:] != "\n":
                out.append("\n")
            if x is skipping:
                skipping = None
            if skipping is None and x is not el and x.tail and not (block and not x.tail.strip()):
                out.append(x.tail)
    return "".join(out).strip("\n")


def _formula(el, depth: int = 0) -> str:
    """A formula as its author typed it, if that was kept, or else in a line."""
    if local(el) == "math":
        typed = el.get("alttext") or next((x.text for x in el.iter("annotation") if "tex" in (x.get("encoding") or "")), "") or ""
        if typed.strip():
            return re.sub(r"^\{\\displaystyle (.*)\}$", r"\1", " ".join(typed.split()))
    name = local(el)
    if depth > 40 or not len(el):
        return " ".join("".join(el.itertext()).split())
    parts = [_formula(c, depth + 1) for c in el if isinstance(c.tag, str) and local(c) not in SKIP]
    boxed = [f"({p})" if len(p) > 1 else p for p in parts]
    if name in ("msup", "msub", "mfrac") and len(parts) == 2:
        return (parts[0] if name != "mfrac" else boxed[0]) + {"msup": "^", "msub": "_", "mfrac": "/"}[name] + boxed[1]
    if name == "msubsup" and len(parts) == 3:
        return f"{parts[0]}_{boxed[1]}^{boxed[2]}"
    return ("\u221a(" + " ".join(parts) + ")") if name == "msqrt" else "".join(parts)


def _fill(new, inner: list) -> None:
    """Put blocks into a list item, quote or caption, without a paragraph around a lone line."""
    if inner and inner[0].tag == "p" and not inner[0].get("class") and all(b.tag in ("ul", "ol") for b in inner[1:]):
        new.text = inner[0].text
        if inner[0].get("id") and not new.get("id"):
            new.set("id", inner[0].get("id"))
        new.extend(list(inner[0]))
        new.extend(inner[1:])
    else:
        new.extend(inner)


def _small(img) -> bool:
    size = lambda k: re.fullmatch(r"\s*(\d+)(?:px)?\s*", img.get(k) or "")  # noqa: E731
    return any((m := size(k)) and int(m[1]) <= 64 for k in ("width", "height")) or bool(_FORMULA.search(_names(img)))


def _drawn_letter(img) -> str:
    """The letter that a small picture stands for: \U0001f642 is one in many blogs."""
    alt = (img.get("alt") or "").strip()
    return alt if 0 < len(alt) <= 8 and not alt.isascii() and re.search(r"emoji|smiley|emoticon", f"{_names(img)} {img.get('src') or ''}", re.I) else ""


def _image(img, url: str):
    """A picture with its real address: many pages put a blank one there until it is scrolled to."""
    choices = [img.get(k) for k in ("data-src", "data-lazy-src", "data-original", "data-lazy", "data-orig-file", "src")]
    parent = img.getparent()
    sets = [img.get("srcset"), img.get("data-srcset"), img.get("data-lazy-srcset")]
    if parent is not None and local(parent) == "picture":
        sets += [s.get("srcset") or s.get("data-srcset") for s in parent.iter("source") if (s.get("type") or "image/jpeg") in ("image/jpeg", "image/png", "image/webp")]
    wide = []
    for s in filter(None, sets):
        before = ""
        for word in s[:50_000].split():
            if before and (m := re.fullmatch(r"(\d{1,5}(?:\.\d{1,3})?)([wx])(?:,(.*))?", word)):
                if not before.startswith("data:"):
                    wide.append((float(m[1]) * (1 if m[2] == "w" else 800), before.lstrip(",")))
                word = m[3] or ""
            before = word
    fitting = sorted(w for w in wide if w[0] <= 1700) or sorted(wide)[:1]
    if fitting and not (img.get("data-orig-file")):
        choices.insert(0, fitting[-1][1])
    if any((img.get(k) or "").strip().removesuffix("px") in ("0", "1") for k in ("width", "height")):
        return None  # it counts visitors
    found = [full for c in choices if c and not c.strip().startswith("data:") and (full := _absolute(url, c))]
    drawn = lambda u: urllib.parse.urlsplit(u).path.lower().endswith((".svg", ".avif"))  # noqa: E731 - which Quire can't use
    src = next((u for u in found if not drawn(u)), found[0] if found else "")
    return etree.Element("img", src=src, alt=_line(img.get("alt") or "", 300)) if src else None


def _tidied(blocks: list, a: Article) -> list:
    """Without what the first page of the book already says, and without what the page says twice."""
    title, people, seen = fold(a.title), {fold(n) for n in a.authors}, 0
    while blocks and seen < 6:
        first, text = blocks[0], _words(blocks[0])
        bare = re.sub(r"^(?:written |posted |published )?(?:by|on):?\s+", "", text, flags=re.I)
        # A whole paragraph about reading time goes, but not a sentence that happens to hold the words.
        left = _READ.sub("", text).strip(" \u00b7\u2022|,") if first.tag == "p" and len(text) < 400 and _READ.search(text) else None
        short = len(text) < 60 and (_only_links(first) or (bool(_day_alone(text)) and a.date in ("", _day_alone(text))))
        if first.tag in ("h2", "h3", "h4", "p") and (short or fold(text) == title or fold(bare) in people):
            blocks.pop(0)
        elif left is not None and (not left or fold(left) in fold(a.description) or _day_alone(left) or fold(re.sub(r"^by\s+", "", left, flags=re.I)) in people):
            blocks.pop(0)
        elif first.tag == "hr":
            blocks.pop(0)
        else:
            break
        seen += 1
    for b in blocks[:6]:
        text = _words(b)
        if (b.tag in HEADINGS and fold(text) == title) or (b.tag == "p" and len(text) < 60 and a.date and _day_alone(text) == a.date):
            blocks.remove(b)
    # A pull quote repeats a sentence in larger letters.
    asides = [b for b in blocks if b.get("class") == "aside"]
    if asides:
        said = [fold("".join(b.itertext())) for b in blocks if b.get("class") != "aside"]
        again = {id(b) for b in asides if len(_words(b)) > 30 and any(fold(_words(b)).strip(" \"'.") in s for s in said)}
        blocks = [b for b in blocks if id(b) not in again]
    while blocks:
        last, text = blocks[-1], _words(blocks[-1])
        about = last.tag == "p" and len(text) < 200 and _only_links(last) and (len(text) < 60 or len(list(last.iter("a"))) > 2)  # its subjects, or "All posts"
        if not (about or last.tag in ("hr", *HEADINGS) or (last.tag == "p" and len(text) < 60 and a.date and _day_alone(text) == a.date)):
            break
        blocks.pop()
    return blocks


# -- the book -----------------------------------------------------------------------------------
def spoken(date: str) -> str:
    y, m, d = [*date.split("-"), "", ""][:3]
    names = "January February March April May June July August September October November December".split()
    return " ".join(filter(None, [d and str(int(d)), m and names[int(m) - 1], y]))


def _build(a: Article, page: Page, progress) -> tuple[EpubBuilder, int]:
    images = [i for b in a.blocks for i in b.iter("img")]
    wanted = list(dict.fromkeys(i.get("src") for i in images))
    got = _pictures(page, list(dict.fromkeys(([a.picture] if a.picture else []) + wanted[:PICTURES])), progress)
    meta = Meta(title=a.title, authors=a.authors, publisher=a.site, pubdate=a.date, language=a.language or "en", description=a.description, tags=a.tags,
                cover=cover(a, got.get(a.picture)))
    b, used, lost = EpubBuilder(meta, a.rtl), {}, set()
    for i in images:
        src, data = i.get("src"), got.get(i.get("src"))
        if name := _add_image(b, data, used, src) if data else None:
            i.set("src", name)
        elif i.getparent().get("class") != "pic" and i.get("alt"):  # in the middle of a sentence, such as a formula
            i.tail = re.sub(r"^\{\\displaystyle (.*)\}$", r"\1", i.get("alt")) + (i.tail or "")
            _drop(i)
        else:
            lost.add(src)
            _without(i)
    a.blocks = [el for el in a.blocks if el.tag not in ("div", "figure") or _words(el) or next(el.iter("img"), None) is not None]
    root = etree.Element("html", lang=a.language or "en", **({"dir": "rtl"} if a.rtl else {}))
    etree.SubElement(root, "head")
    body = etree.SubElement(root, "body")
    body.append(_para("h1", a.title, id="q-title"))
    if a.authors != [a.site]:
        body.append(_para("p", "By " + ", ".join(a.authors), **{"class": "by"}))
    body.append(_para("p", ", ".join(filter(None, [a.site, a.date and spoken(a.date)])), **{"class": "by"}))
    b.toc = [(0, a.title, "article.xhtml")]
    # Places that links lead to get names of Quire's own: a website may use any characters at all.
    links = [x for el in a.blocks for x in el.iter("a") if (x.get("href") or "").startswith("#")]
    asked, places = {urllib.parse.unquote(x.get("href")[1:]) for x in links}, {}
    first, top = True, min((el.tag for el in a.blocks if el.tag in ("h2", "h3", "h4")), default="h2")
    for n, el in enumerate(a.blocks):
        if first and el.tag == "p" and not el.get("class"):
            el.set("class", "start")
            first = False
        for x in el.iter():
            ident = x.attrib.pop("id", None)
            if ident in asked and ident not in places:
                places[ident] = f"q-{len(places)}"
                x.set("id", places[ident])
        body.append(el)
        if el.tag == top:
            if not el.get("id"):
                el.set("id", f"q-part{n}")
            b.toc.append((0, _words(el), f"article.xhtml#{el.get('id')}"))
    for x in links:
        if place := places.get(urllib.parse.unquote(x.get("href")[1:])):
            x.set("href", f"#{place}")
        else:
            del x.attrib["href"]
    body.append(etree.Element("hr"))
    end = _para("p", "From ", **{"class": "by"})
    etree.SubElement(end, "a", href=a.url).text = a.url
    body.append(end)
    b.add_page("article.xhtml", etree.tostring(root, encoding="utf-8", method="xml"), a.title, css=STYLE + (RIGHT if a.rtl else b""))
    return b, len(lost)


def _without(img) -> None:
    """Remove a picture, and the box that was only there for it."""
    box = img.getparent()
    _drop(img)
    while box is not None and box.getparent() is not None and box.tag in ("div", "figure") and next(box.iter("img"), None) is None and (
            box.tag == "figure" or not _words(box)):
        box, old = box.getparent(), box
        _drop(old)


_ONE_AT_A_TIME = threading.Lock()  # a large photo takes a lot of memory to open


def _pictures(page: Page, urls: list[str], progress) -> dict[str, bytes]:
    end, room = time.monotonic() + 90, [ALL_PICTURES]

    def one(url):
        if time.monotonic() > end or room[0] <= 0:
            return None
        try:
            data = _sized(page.get(tidy(url), PICTURE_BYTES, 15)[0])
        except (QuireError, ValueError) as e:
            log.info("a picture was left out: %s", e)
            return None
        room[0] -= len(data or b"")
        return data
    found = {}
    pool = ThreadPoolExecutor(4)
    try:
        for n, (url, data) in enumerate(zip(urls, pool.map(one, urls)), 1):
            progress(.2 + .7 * n / len(urls))
            if data:
                found[url] = data
    finally:
        pool.shutdown(wait=False, cancel_futures=True)  # when somebody presses Stop, the rest isn't asked for
    return found


def _sized(data: bytes) -> bytes | None:
    """A picture that is safe to open and no larger than a Kindle can show."""
    try:
        with Image.open(io.BytesIO(data), formats=PICTURE_KINDS) as im:
            wide, high = im.size
    except Exception:  # noqa: BLE001 - Pillow raises many kinds for a damaged picture
        return None
    if wide <= 2 or high <= 2:
        return None
    if wide <= 1700 and wide * high <= 8_000_000:
        return data
    with _ONE_AT_A_TIME:
        return to_jpeg(data, (1600, 2400) if high < 3 * wide else (1600, 10_000))


# -- a cover ------------------------------------------------------------------------------------
_TINTS = (("#16283f", "#a9d0ff"), ("#1d3226", "#a4dfb8"), ("#3a2c17", "#efd09a"), ("#40231f", "#f6b8ac"), ("#2b2440", "#cdbcf5"))
if sys.platform == "darwin":
    _FONTS = [Path("/System/Library/Fonts"), Path("/System/Library/Fonts/Supplemental"), Path("/Library/Fonts")]
    _BOLD, _PLAIN, _ANY = "Georgia Bold.ttf", "Georgia.ttf", ("Arial Unicode.ttf",)
    _JAPANESE, _CHINESE, _KOREAN = "\u30d2\u30e9\u30ae\u30ce\u89d2\u30b4\u30b7\u30c3\u30af W6.ttc", "Hiragino Sans GB.ttc", "AppleSDGothicNeo.ttc"
else:
    _FONTS = [Path("C:/Windows/Fonts")]
    _BOLD, _PLAIN, _ANY = "georgiab.ttf", "georgia.ttf", ()
    _JAPANESE, _CHINESE, _KOREAN = "YuGothB.ttc", "msyhbd.ttc", "malgunbd.ttf"


def _font(names, size: int):
    for file in (folder / n for n in (*names, *_ANY) for folder in _FONTS):
        try:
            face = ImageFont.truetype(str(file), size)
            if sys.platform == "darwin" and file.suffix == ".ttc":  # it holds every weight, and the first is seldom the bold one
                for n in range(1, 30):
                    if re.search("Bold|W6", face.getname()[1] or ""):
                        break
                    face = ImageFont.truetype(str(file), size, index=n)
            return face
        except OSError:
            pass
    raise OSError("no font")


def cover(a: Article, picture: bytes | None) -> bytes | None:
    """A plain cover with the page's own picture on it, so that it can be told from the others on a shelf."""
    text = a.title + "".join(a.authors) + a.site
    if re.search("[\u0590-\u08ff\u0900-\u0dff\u0e00-\u0eff]", text):
        return None  # these need letters joined up in ways the drawing here can't do. Quire draws its usual one
    wide = bool(re.search("[\u2e80-\u9fff\uac00-\ud7af\uff00-\uffef]", text))
    bold, plain = (_BOLD,), (_PLAIN,)
    if wide:  # none of these has the letters of all three
        chosen = _KOREAN if re.search("[\uac00-\ud7af]", text) else _CHINESE if a.language[:2] == "zh" else _JAPANESE
        bold = plain = (chosen, *(f for f in (_CHINESE, _JAPANESE, _KOREAN) if f != chosen))
    ground, ink = _TINTS[sum(map(ord, a.site)) % len(_TINTS)]
    im = Image.new("RGB", (1000, 1500), ground)
    draw, top = ImageDraw.Draw(im), 150
    try:
        if picture and (jpeg := to_jpeg(picture)):
            with Image.open(io.BytesIO(jpeg)) as p:
                if p.width >= 300 and p.height >= 150:
                    high = min(700, round(1000 * p.height / p.width))
                    im.paste(ImageOps.fit(p, (1000, high), Image.LANCZOS), (0, 0))
                    top = high + 80
        room = 1500 - top - 260
        for size in range(104, 40, -8):
            face = _font(bold, size)
            lines = _wrap(draw, a.title, face, 840, wide)
            if len(lines) * size * 1.2 <= room and all(draw.textlength(line, face) <= 850 for line in lines):
                break
        for line in lines[:int(room // (size * 1.2))]:
            draw.text((80, top), line, font=face, fill="#ffffff")
            top += round(size * 1.2)
        small, y = _font(plain, 44), 1330
        who = ", ".join(a.authors)
        for line, fill in ((who, ink), (a.site if a.site != who else "", ink)):
            if line:
                while draw.textlength(line, small) > 840 and len(line) > 4:
                    line = line[:-2].rstrip(" \u2026") + "\u2026"
                draw.text((80, y), line, font=small, fill=fill)
                y += 62
    except OSError:
        return None
    out = io.BytesIO()
    im.save(out, "JPEG", quality=88)
    return out.getvalue()


def _wrap(draw, text: str, face, width: int, wide: bool) -> list[str]:
    lines, line = [], ""
    for piece in (list(text) if wide else re.findall(r"\S+\s*", text)):
        if line and draw.textlength((line + piece).rstrip(), face) > width:
            lines.append(line.rstrip())
            line = ""
        line += piece
    return lines + [line.rstrip()] if line.strip() else lines
