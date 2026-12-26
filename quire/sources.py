"""Finding free books. Each source knows how to search one place and how to fetch a book from it.

Built in: Project Gutenberg and Standard Ebooks, whose books are out of copyright. People can add any OPDS catalogue they
may download from, such as a library's or their own calibre server. OPDS is the feed format that describes its own search
and downloads, so an address is all it takes.

Environment variables: QUIRE_TIMEOUT (seconds to wait for a website, normally 25), QUIRE_RETRIES (after a dropped connection,
normally 1), HTTPS_PROXY and HTTP_PROXY (as other programs use them), and QUIRE_CATALOGUES, a JSON file with more catalogues:
[{"name": "Mine", "address": "https://example.org/opds", "headers": {"X-Api-Key": "..."}}]
"""
from __future__ import annotations

import base64
import csv
import email.utils
import gzip
import hashlib
import http.client
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from functools import partial
from http.cookiejar import CookieJar
from pathlib import Path

from .epub import parse_html
from .util import QuireError, fold, from_env, human_size, local, match_key, parse_xml, text_of

log = logging.getLogger("quire")
AGENT = {"User-Agent": "Quire/0.1 (desktop ebook library)"}
MAX_BOOK = 300_000_000
KINDS = {"application/epub+zip": "epub", "application/pdf": "pdf", "application/x-mobipocket-ebook": "mobi",
         "application/vnd.amazon.mobi8-ebook": "azw3", "application/x-mobi8-ebook": "azw3", "application/x-cbz": "cbz",
         "application/vnd.comicbook+zip": "cbz", "application/x-fictionbook+xml": "fb2", "text/plain": "txt"}
BEST = ("epub", "azw3", "mobi", "pdf", "cbz", "fb2", "txt")
# Sites that hand out books without the right to. Quire doesn't download from them.
UNLICENSED = re.compile(r"z-?lib|singlelogin|libgen|library-?genesis|annas-archive|sci-?hub|bookfi|b-ok\.|1lib", re.I)


@dataclass
class Found:
    title: str
    authors: list[str]
    language: str = ""
    summary: str = ""
    rights: str = ""
    format: str = "epub"
    size: int = 0
    page: str = ""             # where a person can read about it
    source: str = ""
    source_name: str = ""
    key: str = ""              # what to ask for, once the search has remembered it
    where: str = field(default="", repr=False)  # the source's own handle for the download


class Dropped(QuireError):
    """A connection that broke off, which may well work the next time."""


def _public(address: str) -> bool:
    """Whether an address is out on the internet, also when it is an older one wrapped in a newer one."""
    ip = ipaddress.ip_address(address.split("%")[0])
    if ip.version == 6:
        if ip in ipaddress.ip_network("64:ff9b::/96") or not int(ip) >> 32:
            ip = ipaddress.ip_address(int(ip) & 0xFFFFFFFF)
        elif ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip.is_site_local:
            return False
    return ip.is_global and not ip.is_multicast


def _passing(e: Exception) -> bool:
    why = getattr(e, "reason", e)
    return isinstance(why, (TimeoutError, ConnectionResetError, ConnectionAbortedError, http.client.HTTPException)) and not isinstance(why, http.client.InvalidURL)


def _rest(after: str) -> float:
    """How long a Retry-After asks to wait, which is given in seconds or as a date. A minute when it says nothing useful."""
    try:
        wait = float(after) if re.fullmatch(r"[0-9]{1,9}", after.strip()) else email.utils.parsedate_to_datetime(after).timestamp() - time.time()
    except (ValueError, TypeError, OverflowError):
        return 60
    return min(max(wait, 1), 3600)


class Web:
    """Requests for one source: spaced out, signed in once, and stopped for a while when the site says to slow down."""

    pause = 1.0  # seconds before trying again
    answer = http.client.HTTPResponse
    own = "That catalogue pointed at a private address, so Quire didn't follow it."

    def __init__(self, origin: str, gap: float = 1.0, login: tuple[str, str] | None = None, headers: dict[str, str] | None = None):
        self.origin, self.gap, self.login, self.headers = origin, gap, login, headers or {}
        self.timeout, self.retries = from_env("QUIRE_TIMEOUT", 25, 2, 600), int(from_env("QUIRE_RETRIES", 1, 0, 5))
        self._cookies = CookieJar()  # only in memory, so a session ends with Quire
        self.home = urllib.parse.urlsplit(origin)
        self._next, self._rest, self._lock = 0.0, 0.0, threading.Lock()
        self._opener = urllib.request.build_opener(_Follow(self), urllib.request.HTTPCookieProcessor(self._cookies), _Http(self), _Https(self))

    def allow(self, url: str) -> None:
        """A catalogue may send Quire to another website, but not into the person's own network."""
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise QuireError("That catalogue gave an address Quire can't use.")
        if UNLICENSED.search(parts.hostname):
            raise QuireError("Quire doesn't download from that site.")
        if parts.hostname == self.home.hostname:
            return
        try:
            found = {a[4][0] for a in socket.getaddrinfo(parts.hostname, None)}
        except UnicodeError as e:  # such as a name with nothing between two of its dots
            raise QuireError("That isn't an address Quire can open. Check it.") from e
        except OSError as e:
            raise QuireError(f"{parts.hostname} couldn't be found. Check your internet connection.") from e
        if not all(map(_public, found)):
            raise QuireError(self.own)

    def reach(self, address, timeout=None, source_address=None):
        """Connect, but only to a public address. A name may give another answer now than when it was checked."""
        if address[0].lower() == self.home.hostname:  # the person's own choice, which may be on their own network
            return socket.create_connection(address, timeout)
        problem: OSError = OSError("no address")
        for family, kind, proto, _, where in socket.getaddrinfo(*address, 0, socket.SOCK_STREAM):
            if not _public(where[0]):
                raise QuireError(self.own)
            sock = socket.socket(family, kind, proto)
            try:
                sock.settimeout(timeout)
                sock.connect(where)
                return sock
            except OSError as e:
                sock.close()
                problem = e
        raise problem

    def connection(self, kind, *args, **more):
        c = kind(*args, **more)
        c.response_class, c._create_connection = self.answer, self.reach
        return c

    def request(self, url: str) -> urllib.request.Request:
        self.allow(url)
        r = urllib.request.Request(url, headers=AGENT)
        parts = urllib.parse.urlsplit(url)
        if (parts.scheme, parts.netloc) == (self.home.scheme, self.home.netloc):  # secrets go to nobody else
            for name, value in self.headers.items():
                r.add_unredirected_header(name, value)
            if self.login:
                r.add_unredirected_header("Authorization", "Basic " + base64.b64encode(":".join(self.login).encode()).decode())
        return r

    def open(self, url: str, timeout: float | None = None):
        left, fresh = self.retries, False
        while True:
            try:
                return self._open(url, timeout or self.timeout)
            except Dropped:
                if not left:
                    raise
                left -= 1
                time.sleep(self.pause)
            except QuireError as e:
                # The site may have forgotten the session that its cookie stands for. Signing in afresh settles it.
                if fresh or not self.login or getattr(e.__cause__, "code", 0) not in (401, 403) or not len(self._cookies):
                    raise
                self._cookies.clear()
                fresh = True

    def _open(self, url: str, timeout: float):
        request = self.request(url)
        with self._lock:
            now = time.monotonic()
            if now < self._rest:
                raise QuireError(f"{self.home.hostname} asked Quire to slow down. Try again in {round(self._rest - now) + 1} seconds.")
            wait = self._next - now
            self._next = max(now, self._next) + self.gap
        if wait > 0:
            time.sleep(wait)
        try:
            return self._opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as e:
            e.close()
            if e.code in (429, 503):
                self._rest = time.monotonic() + _rest(e.headers.get("Retry-After") or "")
                raise QuireError(f"{self.home.hostname} is busy or your limit there is used up. Try again later.") from e
            if e.code in (401, 403):
                raise QuireError(f"{self.home.hostname} needs a sign-in, or refused the one it was given.") from e
            raise (Dropped if e.code in (500, 502, 504) else QuireError)(f"{self.home.hostname} answered with an error ({e.code}).") from e
        except QuireError:
            raise
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise (Dropped if _passing(e) else QuireError)(f"{self.home.hostname} couldn't be reached. Check your internet connection.") from e

    def _again(self, work):
        """Do this, and once more from the start if the connection drops half-way."""
        for left in range(self.retries, -1, -1):
            try:
                return work()
            except Dropped as e:
                if not left or getattr(e.__cause__, "code", 0) or "couldn't be reached" in str(e):  # open() has tried those again
                    raise
                time.sleep(self.pause)

    def _dropped(self) -> Dropped:
        return Dropped(f"The connection to {self.home.hostname} dropped. Try again.")

    def read(self, url: str, limit: int = 20_000_000) -> bytes:
        return self._again(lambda: self._read(url, limit))

    def _read(self, url: str, limit: int) -> bytes:
        with self.open(url) as r:
            try:
                data = r.read(limit + 1)
            except (OSError, http.client.HTTPException) as e:
                raise self._dropped() from e
            if len(data) <= limit and r.length:  # it promised more than it sent
                raise self._dropped()
        if len(data) > limit:
            raise QuireError(f"{self.home.hostname} sent more than Quire expected, so it was ignored.")
        return data

    def save(self, url: str, dest: Path, progress=lambda f: None) -> None:
        self._again(lambda: self._save(url, dest, progress))

    def _save(self, url: str, dest: Path, progress) -> None:
        with self.open(url, max(60, self.timeout)) as r:
            size, done = r.length or 0, 0
            if size > MAX_BOOK:
                raise QuireError(f"That file is {human_size(size)}, which is too large.")
            try:
                with open(dest, "wb") as out:
                    while True:
                        try:
                            chunk = r.read(1 << 16)
                        except (OSError, http.client.HTTPException) as e:
                            raise self._dropped() from e
                        if not chunk:
                            break
                        out.write(chunk)
                        done += len(chunk)
                        if done > MAX_BOOK:
                            raise QuireError("That file is too large.")
                        progress(min(1.0, done / size) if size else 0)
            except OSError as e:
                raise QuireError(f"The download couldn't be saved on this computer ({e.strerror or type(e).__name__}).") from e
        if size and done != size:
            raise Dropped("The download was cut short. Try again.")


class _Http(urllib.request.HTTPHandler):
    def __init__(self, web: Web):
        super().__init__()
        self.web = web

    def http_open(self, req):
        # Through a proxy, the connection is to the proxy, which may well be on this network.
        return super().http_open(req) if req.has_proxy() else self.do_open(partial(self.web.connection, http.client.HTTPConnection), req)


class _Https(urllib.request.HTTPSHandler):
    def __init__(self, web: Web):
        super().__init__()
        self.web = web

    def https_open(self, req):
        return super().https_open(req) if req._tunnel_host else self.do_open(partial(self.web.connection, http.client.HTTPSConnection), req, context=self._context)


class _Follow(urllib.request.HTTPRedirectHandler):
    def __init__(self, web: Web):
        self.web = web

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.web.allow(newurl)
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        return self.web.request(new.full_url) if new else None


class BookSource:
    """What every source can do."""

    id = name = home = ""
    agents = True   # whether the site welcomes AI assistants; if not, only a person can use it, in Quire's window
    removable = False

    def search(self, query: str) -> list[Found]:
        raise NotImplementedError

    def fetch(self, book: Found, dest: Path, progress) -> None:
        raise NotImplementedError


class Gutenberg(BookSource):
    """Gutenberg asks programs not to use its search page and offers its whole catalogue instead, so that is searched here."""

    id, name, home = "gutenberg", "Project Gutenberg", "https://www.gutenberg.org/"
    CATALOGUE = "https://www.gutenberg.org/cache/epub/feeds/pg_catalog.csv.gz"

    def __init__(self, folder: Path, web: Web | None = None):
        self.file, self.web = folder / "gutenberg.csv.gz", web or Web(self.home, 2.0)
        self._books: list[tuple] | None = None
        self._lock = threading.Lock()

    def _load(self) -> list[tuple]:
        with self._lock:
            old = time.time() - self.file.stat().st_mtime > 30 * 86400 if self.file.is_file() else True
            if self._books is not None and not old:
                return self._books
            if old:
                tmp = self.file.with_suffix(".part")
                try:
                    self.web.save(self.CATALOGUE, tmp)
                    with gzip.open(tmp) as f:
                        if not f.read(200).startswith(b"Text#"):
                            raise QuireError("Project Gutenberg's catalogue has changed, so Quire can't read it.")
                    os.replace(tmp, self.file)
                except (QuireError, OSError, EOFError) as e:
                    if not self.file.is_file():
                        raise e if isinstance(e, QuireError) else QuireError("Project Gutenberg's catalogue couldn't be downloaded.") from e
                    log.info("using last month's Gutenberg catalogue: %s", e)
                    os.utime(self.file, (time.time() - 29 * 86400,) * 2)  # try again tomorrow
                finally:
                    tmp.unlink(missing_ok=True)
            books = []
            with gzip.open(self.file, "rt", encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    if row.get("Type") == "Text" and (row.get("Text#") or "").isdigit():
                        title, people = " ".join((row["Title"] or "").split()), _people(row["Authors"] or "")
                        books.append((int(row["Text#"]), title, people, row["Language"] or "", row["Subjects"] or "",
                                      fold(f"{title} {' '.join(people)}"), fold(row["Subjects"] or "")))
            self._books = books
            return books

    def search(self, query):
        words = fold(query).split()
        if not words:
            return []
        want, hits = set(match_key(query).split()), []
        for n, title, people, language, subjects, name, about in self._load():
            if all(w in name for w in words):
                rank = 0 if set(match_key(title).split()) <= want else 1 if name.startswith(words[0]) else 2
            elif all(w in name or w in about for w in words):
                rank = 3
            else:
                continue
            hits.append((rank, not language.startswith("en"), n, title, people, language, subjects))
        hits.sort()
        return [Found(title, people, language, subjects[:200], "Free of copyright in the USA. Elsewhere, check your country's rules.",
                      page=f"{self.home}ebooks/{n}", where=str(n)) for _, _, n, title, people, language, subjects in hits[:30]]

    def fetch(self, book, dest, progress):
        self.web.save(f"{self.home}ebooks/{int(book.where)}.epub3.images", dest, progress)


def _people(text: str) -> list[str]:
    """'Stoker, Bram, 1847-1912; Someone, Else [Editor]' to ['Bram Stoker']: writers first, helpers only if there are none."""
    out, helpers = [], []
    for one in filter(None, (p.strip() for p in text.split(";"))):
        role = re.search(r"\[([^\]]+)\]\s*$", one)
        parts = [p.strip() for p in re.sub(r"\[[^\]]*\]", "", one).split(",")]
        parts = [re.sub(r"\s*\([^)]*\)", "", p) for p in parts if p and not re.search(r"\d{3,4}|\bBCE?\b", p)]
        name = " ".join([*parts[1:2], parts[0], *parts[2:]]) if parts else ""
        if name:
            (helpers if role else out).append(name)
    return out or helpers


class StandardEbooks(BookSource):
    """Carefully made editions of public domain books. The site asks AI agents not to download, so agents is off."""

    id, name, home, agents = "standard", "Standard Ebooks", "https://standardebooks.org/", False

    def __init__(self, web: Web | None = None):
        self.web = web or Web(self.home, 2.0)

    def search(self, query):
        page = parse_html(self.web.read(f"{self.home}ebooks?" + urllib.parse.urlencode({"query": query, "per-page": 24}), 5_000_000))
        out = []
        for el in page.iter():
            where = el.get("about") or "" if isinstance(el.tag, str) else ""
            if el.get("typeof") != "schema:Book" or not re.fullmatch(r"/ebooks(/\w[\w.-]*){2,5}", where):
                continue
            title, people, inside = "", [], set()
            for x in el.iter():
                if x.get("typeof") == "schema:Person":
                    name = next((text_of(n) for n in x.iter() if n.get("property") == "schema:name"), "")
                    people += [name] if name else []
                    inside |= set(x.iter())
            for x in el.iter():
                if x.get("property") == "schema:name" and x not in inside:
                    title = title or text_of(x)
            if title:
                out.append(Found(title, people, "en", rights="Free of copyright in the USA. Elsewhere, check your country's rules.",
                                 page=self.home.rstrip("/") + where, where=where))
        return out

    def fetch(self, book, dest, progress):
        name = book.where.removeprefix("/ebooks/").replace("/", "_")
        self.web.save(f"{self.home.rstrip('/')}{book.where}/downloads/{name}.epub?source=download", dest, progress)


class Opds(BookSource):
    """Any OPDS catalogue, by address."""

    removable = True

    def __init__(self, id: str, name: str, address: str, login: tuple[str, str] | None = None, web: Web | None = None,
                 headers: dict[str, str] | None = None):
        self.id, self.name, self.home = id, name, address
        self.web = web or Web(address, 1.0, login, headers)
        self._search = ""

    def _feed(self, url: str):
        try:
            return parse_xml(self.web.read(url))
        except (ValueError, SyntaxError) as e:
            raise QuireError(f"{self.name} didn't answer with an OPDS catalogue. Check the address.") from e

    @staticmethod
    def _links(el):
        return [(x.get("rel") or "", (x.get("type") or "").split(";")[0].strip().lower(), x.get("href") or "", x)
                for x in el if local(x) == "link" and x.get("href")]

    def template(self) -> str:
        """The address to search at, with {searchTerms} in it."""
        if self._search:
            return self._search
        root = self._feed(self.home)
        if local(root) != "feed":
            raise QuireError("That address isn't an OPDS catalogue. Look for one called OPDS or catalogue feed on the site.")
        found = next(((kind, href) for rel, kind, href, _ in self._links(root) if rel == "search"), None)
        if found is None:
            raise QuireError(f"{self.name} has no search that Quire can use.")
        kind, href = found
        address = urllib.parse.urljoin(self.home, href)
        if "{searchTerms}" not in href and kind == "application/opensearchdescription+xml":
            urls = [x for x in self._feed(address).iter() if local(x) == "Url" and "{searchTerms}" in (x.get("template") or "")]
            best = next((x for x in urls if "atom" in (x.get("type") or "")), None)
            if best is None:
                raise QuireError(f"{self.name} has no search that Quire can use.")
            address = urllib.parse.urljoin(address, best.get("template"))
        if "{searchTerms}" not in address:
            raise QuireError(f"{self.name} has no search that Quire can use.")
        self._search = address
        return address

    def search(self, query):
        url = self.template().replace("{searchTerms}", urllib.parse.quote(query))
        url = re.sub(r"\{(startIndex|startPage)\??\}", "1", re.sub(r"\{count\??\}", "30", url))
        url = re.sub(r"\{[^}]*\}", "", url)
        out = []
        for entry in (e for e in self._feed(url) if local(e) == "entry"):
            offers = {}
            for rel, kind, href, _ in self._links(entry):
                # Buying, borrowing and samples have endings of their own; only plain downloads count.
                if rel in ("http://opds-spec.org/acquisition", "http://opds-spec.org/acquisition/open-access") and kind in KINDS:
                    offers.setdefault(KINDS[kind], (urllib.parse.urljoin(url, href), kind))
            if not offers:
                continue
            get = lambda *names: next((text_of(x) for x in entry if local(x) in names and text_of(x)), "")  # noqa: E731
            fmt = min(offers, key=BEST.index)
            people = [text_of(n) for a in entry if local(a) == "author" for n in a if local(n) == "name" and text_of(n)]
            out.append(Found(get("title") or "Untitled", people, get("language"), get("summary", "content")[:300], get("rights"),
                             fmt, where=offers[fmt][0]))
        return out[:40]

    def fetch(self, book, dest, progress):
        self.web.save(book.where, dest, progress)


def _address(text: str) -> urllib.parse.SplitResult:
    """A catalogue's address, if Quire can use it."""
    try:
        parts = urllib.parse.urlsplit(text)
        sound = parts.scheme in ("http", "https") and parts.hostname and "@" not in parts.netloc and parts.port != 0
    except ValueError:  # a port that isn't a number, or half an IPv6 address
        sound = False
    if not sound:
        raise QuireError("Enter the address of the catalogue, such as https://example.org/opds.")
    if UNLICENSED.search(parts.hostname):
        raise QuireError("Quire doesn't download from that site.")
    return parts


def _holds_key(parts: urllib.parse.SplitResult) -> bool:
    """Some servers, such as Kavita, put a private key in the address itself."""
    return bool(re.search(r"(?i)key|token|auth|pass|secret", parts.query) or re.search(r"(?=[\w-]*\d)[\w-]{16,}", f"{parts.path}?{parts.query}"))


def _open_to_all(host: str) -> bool:
    """Whether this host is out on the internet, not on this computer or the person's own network."""
    try:
        return any(_public(a[4][0]) for a in socket.getaddrinfo(host, None))
    except OSError:
        return True


def _from_file() -> list[Opds]:
    """The catalogues in the file that QUIRE_CATALOGUES names."""
    file, out = os.environ.get("QUIRE_CATALOGUES"), []
    if not file:
        return out
    try:
        for one in json.loads(Path(file).read_text(encoding="utf-8")):
            address, headers = one["address"], {str(k): str(v) for k, v in (one.get("headers") or {}).items()}
            host = _address(address).hostname
            if any(not re.fullmatch(r"[\w-]+", k) or k.lower() in ("host", "user-agent", "content-length") or re.search(r"[\r\n]", v) for k, v in headers.items()):
                raise ValueError
            out.append(Opds("file-" + hashlib.sha256(address.encode()).hexdigest()[:10], str(one.get("name") or host)[:60], address, headers=headers))
            out[-1].removable = False
    except (OSError, ValueError, KeyError, TypeError, AttributeError, QuireError) as e:
        log.warning("the file in QUIRE_CATALOGUES can't be used from entry %d on (%s)", len(out) + 1, type(e).__name__)  # it may hold keys
    return out


class Finder:
    """All the sources, searched together. One that fails is reported and the rest still answer."""

    def __init__(self, folder: Path, setting, save_setting, vault, built_in: list[BookSource] | None = None):
        self._setting, self._save, self._vault = setting, save_setting, vault
        self._built_in = [Gutenberg(folder), StandardEbooks(), *_from_file()] if built_in is None else built_in
        self._made: dict[str, Opds] = {}
        self._results: OrderedDict[str, Found] = OrderedDict()
        self._lock = threading.Lock()

    def sources(self) -> list[BookSource]:
        out = list(self._built_in)
        for s in self._setting("catalogues", []):
            if s["id"] not in self._made:
                password = self._vault.load(f"Quire/catalogue/{s['id']}") if s.get("user") else None
                address = s.get("hidden") and self._vault.load(f"Quire/address/{s['id']}") or s["address"]
                self._made[s["id"]] = Opds(s["id"], s["name"], address, (s["user"], password or "") if s.get("user") else None)
            out.append(self._made[s["id"]])
        return out

    def add(self, name: str, address: str, user: str = "", password: str = "") -> None:
        address, name, user = address.strip(), " ".join(name.split())[:60], user.strip()
        if "://" not in address:
            address = "https://" + address
        parts, hidden = _address(address), _holds_key(_address(address))
        if user and parts.scheme == "http" and _open_to_all(parts.hostname):
            raise QuireError("That address would send your password where others can read it. Use one that starts with https.")
        have = self._setting("catalogues", [])
        ident = "opds-" + hashlib.sha256(address.encode()).hexdigest()[:10]
        if any(s["id"] == ident or s["address"].casefold() == address.casefold() for s in have):
            raise QuireError("That catalogue is already in the list.")
        source = Opds(ident, name or parts.hostname, address, (user, password) if user else None)
        source.template()  # proves that it answers and can be searched
        if user:
            self._vault.save(user, password, f"Quire/catalogue/{ident}")
        if hidden:  # it's as good as a password, and the catalogue of books gets copied to other places
            self._vault.save("Quire", address, f"Quire/address/{ident}")
        self._made[ident] = source
        self._save("catalogues", [*have, {"id": ident, "name": source.name, "address": f"{parts.scheme}://{parts.netloc}" if hidden else address,
                                          "user": user, "hidden": hidden}])

    def remove(self, ident: str) -> None:
        have = self._setting("catalogues", [])
        if any(s["id"] == ident and s.get("user") for s in have):
            self._vault.forget(f"Quire/catalogue/{ident}")
        if any(s["id"] == ident and s.get("hidden") for s in have):
            self._vault.forget(f"Quire/address/{ident}")
        self._made.pop(ident, None)
        self._save("catalogues", [s for s in have if s["id"] != ident])

    def search(self, query: str, agent: bool = False) -> dict:
        query = " ".join(query.split())[:200]
        if not query:
            raise QuireError("Enter a title or an author.")
        sources = [s for s in self.sources() if s.agents or not agent]
        lists, problems = [], []

        def ask(source):
            try:
                return source.search(query), None
            except QuireError as e:
                return [], str(e)
            except Exception as e:  # one odd catalogue must not hide the others
                log.exception("searching %s", source.name)
                return [], f"{source.name} gave an answer Quire couldn't read ({type(e).__name__})."
        with ThreadPoolExecutor(6) as pool:
            for source, (found, problem) in zip(sources, pool.map(ask, sources)):
                if problem:
                    problems.append({"source": source.name, "message": problem})
                for f in found:
                    f.source, f.source_name = source.id, source.name
                lists.append(found)
        want = match_key(query)
        every = [f for n in range(max(map(len, lists), default=0)) for one in lists for f in one[n:n + 1]]
        every.sort(key=lambda f: match_key(f.title) != want)
        with self._lock:
            for f in every:
                f.key = secrets.token_hex(8)
                self._results[f.key] = f
            while len(self._results) > 2000:
                self._results.popitem(last=False)
        return {"results": [{k: v for k, v in asdict(f).items() if k != "where"} for f in every], "problems": problems}

    def result(self, key: str, agent: bool = False) -> tuple[BookSource, Found]:
        book = self._results.get(key)
        source = next((s for s in self.sources() if book and s.id == book.source), None)
        if source is None:
            raise QuireError("That search result has expired. Search again.")
        if agent and not source.agents:
            raise QuireError(f"{source.name} asks AI assistants not to download. Get this one in Quire's own window.")
        return source, book
