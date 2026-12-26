"""Z-Library book search and the shared HTTP transport used by article imports."""
from __future__ import annotations

import base64
import email.utils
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
from dataclasses import asdict, dataclass, field
from functools import partial
from http.cookiejar import CookieJar
from pathlib import Path

from .tools import use_mac_certificates
from .util import QuireError, from_env, human_size, match_key

use_mac_certificates()
log = logging.getLogger("quire")
AGENT = {"User-Agent": "Quire/0.1 (desktop ebook library)"}
MAX_BOOK = 300_000_000
KINDS = {"application/epub+zip": "epub", "application/pdf": "pdf", "application/x-mobipocket-ebook": "mobi",
         "application/vnd.amazon.mobi8-ebook": "azw3", "application/x-mobi8-ebook": "azw3", "application/x-cbz": "cbz",
         "application/vnd.comicbook+zip": "cbz", "application/x-fictionbook+xml": "fb2", "text/plain": "txt"}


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
    rating: float | None = None  # Z-Library's supplied rating, out of five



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
        self._rest_status = 0
        self._opener = urllib.request.build_opener(_Follow(self), urllib.request.HTTPCookieProcessor(self._cookies), _Http(self), _Https(self))

    def allow(self, url: str) -> None:
        """A catalogue may send Quire to another website, but not into the person's own network."""
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise QuireError("That catalogue gave an address Quire can't use.")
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

    def request(self, url: str, headers: dict[str, str] | None = None, data: bytes | None = None) -> urllib.request.Request:
        self.allow(url)
        r = urllib.request.Request(url, data, headers=AGENT)
        r.asked = headers or {}  # kept for when the site sends this on to another of its pages
        parts = urllib.parse.urlsplit(url)
        if (parts.scheme, parts.netloc) == (self.home.scheme, self.home.netloc):  # secrets go to nobody else
            for name, value in {**self.headers, **r.asked}.items():
                r.add_unredirected_header(name, value)
            if self.login:
                r.add_unredirected_header("Authorization", "Basic " + base64.b64encode(":".join(self.login).encode()).decode())
        return r

    def enter(self) -> int:
        """Sign in, where that has to happen before anything else. Returns the number of the session."""
        return 0

    def renew(self, session: int) -> bool:
        """Forget a session that the site no longer accepts. Returns whether asking again could help."""
        if not self.login or not len(self._cookies):
            return False
        self._cookies.clear()
        return True

    def open(self, url: str, timeout: float | None = None, headers: dict[str, str] | None = None):
        left, fresh = self.retries, False
        while True:
            session = 0
            try:
                session = self.enter()
                return self._open(url, timeout or self.timeout, headers)
            except Dropped:
                if not left:
                    raise
                left -= 1
                time.sleep(self.pause)
            except QuireError as e:
                # The site may have forgotten the session that its cookie stands for. Signing in afresh settles it.
                if fresh or getattr(e.__cause__, "code", 0) not in (401, 403) or not self.renew(session):
                    raise
                fresh = True

    def _open(self, url: str, timeout: float, headers: dict[str, str] | None = None, data: bytes | None = None):
        request = self.request(url, headers, data)
        with self._lock:
            now = time.monotonic()
            if now < self._rest:
                if self._rest_status == 503:
                    raise QuireError(f"{self.home.hostname} was temporarily unavailable (HTTP 503). Try again in {round(self._rest - now) + 1} seconds.")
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
                self._rest_status = e.code
                why = "is rate limiting requests (HTTP 429)" if e.code == 429 else "is temporarily unavailable (HTTP 503)"
                raise QuireError(f"{self.home.hostname} {why}. Try again later.") from e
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

    def read(self, url: str, limit: int = 20_000_000, headers: dict[str, str] | None = None) -> bytes:
        return self._again(lambda: self._read(url, limit, headers))

    def _read(self, url: str, limit: int, headers: dict[str, str] | None) -> bytes:
        with self.open(url, headers=headers) as r:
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
        return self.web.request(new.full_url, getattr(req, "asked", None)) if new else None



class BookSource:
    """What every source can do."""

    id = name = home = ""
    removable = False

    def search(self, query: str) -> list[Found]:
        raise NotImplementedError

    def fetch(self, book: Found, dest: Path, progress) -> None:
        raise NotImplementedError



def _block(given, what: str, may: tuple[str, ...], must: tuple[str, ...] = ()) -> dict:
    """One {...} of the settings, once its names are known to be right. Messages never hold a value: it may be a secret."""
    if not isinstance(given, dict):
        raise QuireError(f"{what} has to be an object")
    if odd := set(given) - {*may, *must}:
        raise QuireError(f"{what} has settings Quire doesn't know: {', '.join(sorted(odd))}")
    if gone := [k for k in must if not given.get(k)]:
        raise QuireError(f"{what} needs {', '.join(gone)}")
    return given



def _texts(given, what: str) -> dict[str, str]:
    if not isinstance(given or {}, dict) or not all(isinstance(v, str) for v in (given or {}).values()):
        raise QuireError(f"{what} has to be an object with text values")
    return dict(given or {})



def _filled(value, known):
    """Put known("NAME") wherever the settings say ${NAME}."""
    if isinstance(value, dict):
        return {k: _filled(v, known) for k, v in value.items()}
    if isinstance(value, list):
        return [_filled(v, known) for v in value]
    return re.sub(r"\$\{(\w+)\}", lambda m: known(m[1]), value) if isinstance(value, str) else value



def _link(page: str, href: str) -> str:
    """A link on a page as a whole address, or nothing if it isn't one for a website."""
    try:
        url = urllib.parse.urlsplit(urllib.parse.urljoin(page, href.strip()))
        path, query = (urllib.parse.quote(x, safe="%/:=&?~+!$,;'@()*[]") for x in (url.path, url.query))
        return url._replace(path=path, query=query, fragment="").geturl() if url.scheme in ("http", "https") and url.hostname else ""
    except ValueError:
        return ""



def _bytes(text: str) -> int:
    """A size given as '1048576' or '1.5 MB'. Nothing when it's neither."""
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    if text.isdecimal():
        return int(text)
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*([KMGT]?)i?B", text, re.I)
    return int(float(m[1].replace(",", ".")) * 1024 ** " KMGT".index(m[2].upper() or " ")) if m else 0



def _dotenv(file: Path) -> dict[str, str]:
    """The NAME=value lines of a .env file."""
    try:
        lines = file.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, ValueError):
        return {}
    found = (re.fullmatch(r"\s*(?:export\s+)?(\w+)\s*=\s*(.*?)\s*", x) for x in lines)
    return {m[1]: m[2][1:-1] if len(m[2]) > 1 and m[2][0] == m[2][-1] and m[2][0] in "'\"" else m[2] for m in found if m}



class NeedsSetup(QuireError):
    """The search program isn't there or doesn't start. Setting it up again helps."""


class Finder:
    """Z-Library only. Search failures remain visible without losing the rest of the app."""

    def __init__(self, source=None):
        if source is None:
            from .zlibrary_source import configured
            source = configured()
        self._source = source
        self._results: OrderedDict[str, Found] = OrderedDict()
        self._lock = threading.Lock()

    def sources(self):
        return [self._source]

    def reload(self) -> None:
        """Take over a login that was typed in or forgotten."""
        from .zlibrary_source import configured
        self._source = configured()

    def search(self, query: str, agent: bool = False) -> dict:
        query = " ".join(query.split())[:200]
        if not query:
            raise QuireError("Enter a title or an author.")
        source = self._source
        try:
            found = source.search(query)
        except QuireError as e:
            return {"results": [], "problems": [{"source": source.name, "message": str(e), "setup": isinstance(e, NeedsSetup)}]}
        except Exception as e:
            log.warning("Z-Library search failed (%s)", type(e).__name__)
            return {"results": [], "problems": [{"source": source.name, "message": "Z-Library returned an unreadable response."}]}
        found.sort(key=lambda f: match_key(f.title) != match_key(query))
        with self._lock:
            for f in found:
                f.source, f.source_name, f.key = source.id, source.name, secrets.token_hex(8)
                self._results[f.key] = f
            while len(self._results) > 2000:
                self._results.popitem(last=False)
        return {"results": [{k: v for k, v in asdict(f).items() if k != "where"} for f in found], "problems": []}

    def result(self, key: str, agent: bool = False) -> tuple[BookSource, Found]:
        with self._lock:
            book = self._results.get(key)
        if book is None or book.source != self._source.id:
            raise QuireError("That search result has expired. Search again.")
        return self._source, book
