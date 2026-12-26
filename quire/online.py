"""Look up book details. Used only when the person asks; sends just the title, author or ISBN."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from .epub import clean_date
from .meta import Meta
from .util import QuireError, isbn_clean, match_key

COVER_HOSTS = {"covers.openlibrary.org", "books.google.com", "books.googleusercontent.com"}
REDIRECT_HOSTS = re.compile(r"(^|\.)(openlibrary\.org|archive\.org|google\.com|googleusercontent\.com|googleapis\.com)$")


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urllib.parse.urlsplit(newurl)
        if parts.scheme != "https" or not REDIRECT_HOSTS.search(parts.hostname or ""):
            raise urllib.error.HTTPError(newurl, code, "redirect refused", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_Redirects)


def _get(url: str, limit: int) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Quire/0.1 (desktop ebook library)"})
    with _opener.open(req, timeout=15) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("response too large")
    return data


def search(title: str, author: str = "", isbn: str = "") -> list[dict]:
    isbn = isbn_clean(isbn) or ""
    if not title and not isbn:
        raise QuireError("Enter a title or an ISBN to look up.")
    with ThreadPoolExecutor(4) as pool:
        # An ISBN can be wrong, so the title is looked up as well.
        asks = ([("", "", isbn)] if isbn else []) + ([(title, author, "")] if title else [])
        jobs = [pool.submit(source, *ask) for ask in asks for source in (_open_library, _google)]
    results, failed = [], 0
    for j in jobs:
        try:
            results += j.result()
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            failed += 1
    if failed == len(jobs):
        raise QuireError("Open Library and Google Books couldn't be reached. Check your internet connection.")
    want = match_key(title)
    results.sort(key=lambda r: (match_key(r["title"]) != want, not r.get("cover_url")))
    seen, out = set(), []
    for r in results:
        key = (r["source"], r["title"], tuple(r["authors"]), r["pubdate"], r["cover_url"])
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out[:20]


def _alike(a: str, b: str) -> bool:
    main = lambda t: match_key(re.split(r"[:(]", t)[0])  # noqa: E731 - a subtitle may be on one side only
    return bool(main(a)) and (match_key(a) == match_key(b) or main(a) == main(b))


def blanks(have: Meta) -> dict:
    """What the two sites can add to a book, for the details it lacks. {} unless the match is beyond doubt."""
    missing = [k for k in ("description", "pubdate", "publisher", "tags", "cover_url")
               if not (have.cover if k == "cover_url" else getattr(have, k))]
    isbn = isbn_clean(have.identifiers.get("isbn", "")) or ""
    if not missing or not have.title or not (have.authors or isbn):
        return {}
    writers, out = {match_key(a) for a in have.authors}, {}
    for r in search(have.title, have.authors[0] if have.authors else "", isbn):
        same_edition = bool(isbn) and r["isbn"] == isbn
        if not _alike(r["title"], have.title) or not (writers & {match_key(a) for a in r["authors"]} or (same_edition and not writers)):
            continue
        for k in missing:
            # Who published it, and when, differ between editions; Open Library's date is the first one.
            if k == "publisher" and not same_edition or k == "pubdate" and not (same_edition or r["source"] == "Open Library"):
                continue
            if r.get(k) and k not in out:
                out[k] = r[k]
    return out


def _open_library(title, author, isbn):
    q = {"limit": "8", "fields": "title,author_name,first_publish_year,isbn,cover_i,publisher,subject,language"}
    if isbn:
        q["isbn"] = isbn
    else:
        q["title"] = title
        if author:
            q["author"] = author
    data = json.loads(_get("https://openlibrary.org/search.json?" + urllib.parse.urlencode(q), 5_000_000))
    out = []
    for d in data.get("docs", []):
        cover = d.get("cover_i")
        out.append({"source": "Open Library", "title": d.get("title", ""), "authors": d.get("author_name", [])[:6],
                    "pubdate": str(d.get("first_publish_year") or ""), "publisher": "" if not isbn else (d.get("publisher") or [""])[0],
                    "tags": [s for s in d.get("subject", []) if len(s) < 40][:6], "isbn": isbn, "description": "",
                    "cover_url": f"https://covers.openlibrary.org/b/id/{int(cover)}-L.jpg" if cover else ""})
    return out


def _google(title, author, isbn):
    q = f"isbn:{isbn}" if isbn else f'intitle:"{title}"' + (f' inauthor:"{author}"' if author else "")
    data = json.loads(_get("https://www.googleapis.com/books/v1/volumes?" +
                           urllib.parse.urlencode({"q": q, "maxResults": "8", "printType": "books"}), 5_000_000))
    out = []
    for item in data.get("items", []):
        v = item["volumeInfo"]
        ids = {i["type"]: i["identifier"] for i in v.get("industryIdentifiers", [])}
        cover = (v.get("imageLinks") or {}).get("thumbnail", "")
        out.append({"source": "Google Books", "title": ": ".join(filter(None, (v.get("title"), v.get("subtitle")))),
                    "authors": v.get("authors", []), "pubdate": clean_date(v.get("publishedDate", "")),
                    "publisher": v.get("publisher", ""), "tags": v.get("categories", []),
                    "isbn": isbn_clean(ids.get("ISBN_13") or ids.get("ISBN_10") or "") or "",
                    "description": v.get("description", ""), "language": v.get("language", ""),
                    "cover_url": cover.replace("http://", "https://").replace("&edge=curl", "")})
    return out


def fetch_cover(url: str) -> bytes:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in COVER_HOSTS:
        raise QuireError("That cover isn't from a source Quire uses.")
    try:
        return _get(url, 20_000_000)
    except (OSError, ValueError) as e:
        raise QuireError("The cover couldn't be downloaded.") from e
