"""Look up book details. Used only when the person asks; sends just the title, author or ISBN."""
from __future__ import annotations

import difflib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor

from .epub import clean_date
from .meta import Meta
from .themes import STORIES, themes
from .util import QuireError, fold, isbn_clean, match_key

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
    req = urllib.request.Request(url, headers={"User-Agent": "Quire/0.2 (desktop ebook library)"})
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
        if "description" in missing and "description" not in out and _WORK.fullmatch(r.get("work", "")):
            try:
                out |= {"description": said} if (said := details([r["work"]]).get(r["work"])) else {}
            except QuireError:  # the rest is still worth having
                pass
    return out


def _open_library(title, author, isbn):
    q = {"limit": "8", "fields": "key,title,author_name,first_publish_year,isbn,cover_i,publisher,subject,language"}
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
        out.append({"source": "Open Library", "work": str(d.get("key") or ""), "title": d.get("title", ""), "authors": d.get("author_name", [])[:6],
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


# -- looking for a book to read. Only Open Library: Google Books no longer answers programs without a key of their own.
_EDITION = re.compile(r"\W*\b(collector.s|deluxe|special|anniversary|illustrated) edition\W*$", re.I)
_WORK = re.compile(r"/works/OL[0-9]{1,12}W")


def _site(address: str) -> dict:
    try:
        try:
            data = _get("https://openlibrary.org" + address, 5_000_000)
        except urllib.error.HTTPError as e:
            if e.code < 500:
                raise
            time.sleep(.5)  # it is often busy for a moment only
            data = _get("https://openlibrary.org" + address, 5_000_000)
        got = json.loads(data)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError) as e:
        raise QuireError("Open Library couldn't be reached. Check your internet connection, or try again in a minute.") from e


_FIELDS = ("key,title,subtitle,author_name,first_publish_year,cover_i,number_of_pages_median,ratings_average,ratings_count,already_read_count,"
           "want_to_read_count,subject,first_sentence,ratings_count_1,ratings_count_2,ratings_count_3,ratings_count_4,ratings_count_5,"
           "editions,editions.title,editions.cover_i,editions.language")
_ENGLISH = re.compile(r"\b(the|and|was|of|to|is|in|it|that)\b", re.I)
_LANGUAGES = {"en": "eng", "de": "ger", "fr": "fre", "es": "spa", "it": "ita", "pt": "por", "nl": "dut", "sv": "swe", "da": "dan", "no": "nor",
              "fi": "fin", "pl": "pol", "ru": "rus", "ja": "jpn", "zh": "chi", "ko": "kor", "tr": "tur", "cs": "cze", "el": "gre"}
# Where a library's word for a theme isn't the theme's own name.
_SUBJECTS = {"AI": "artificial intelligence", "Startups": "entrepreneurship", "Careers": "career", "Self-improvement": "self-help",
             "Money": "personal finance", "Food": "cooking", "Sci-fi": "science fiction", "Mystery": "mystery fiction", "Japanese": "japanese fiction",
             "Classics": "classic literature", "Plays": "drama", "Comics": "graphic novels"}


def _first_line(said, language: str) -> str:
    """How a book begins, where somebody wrote that down in the person's language. Only English can be told apart."""
    lines = [" ".join(str(s).split()) for s in said] if isinstance(said, list) and language == "en" else []
    return next((s for s in lines if 20 <= len(s) <= 260 and len(_ENGLISH.findall(s)) >= 2), "")


def _found(query: str | dict, language: str, limit: int = 30, sort: str = "", quick: bool = False) -> list[dict]:
    """What Open Library has for this, with titles and covers in the person's language where there are any. quick does without those,
    which takes about half as long and finds the same books in the same order."""
    fields = ",".join(f for f in _FIELDS.split(",") if not quick or not f.startswith("editions"))
    ask = (query if isinstance(query, dict) else {"q": query}) | {"limit": str(limit), "fields": fields, "lang": language} | ({"sort": sort} if sort else {})
    out = []
    for d in _site("/search.json?" + urllib.parse.urlencode(ask)).get("docs") or []:
        if not isinstance(d, dict) or not _WORK.fullmatch(str(d.get("key"))) or not d.get("title"):
            continue
        many = lambda k, d=d: d[k] if isinstance(d.get(k), int) and d[k] > 0 else 0  # noqa: E731
        own = next(iter((d.get("editions") or {}).get("docs") or []), {})
        if _LANGUAGES.get(language) not in (own.get("language") or []) or not own.get("title"):
            own = {}
        cover, rated = own.get("cover_i") or d.get("cover_i"), many("ratings_count")
        out.append({"key": d["key"], "title": _EDITION.sub("", str(own.get("title") or d["title"])).strip(" ."), "subtitle": str(d.get("subtitle") or ""), "authors": [str(a) for a in (d.get("author_name") or [])[:4]],
                    "year": many("first_publish_year") or None, "pages": many("number_of_pages_median") or None,
                    "cover": f"https://covers.openlibrary.org/b/id/{cover}-L.jpg" if type(cover) is int and cover > 0 else "",
                    "rating": round(float(d["ratings_average"]), 1) if rated and isinstance(d.get("ratings_average"), (int, float)) else None, "rated": rated,
                    "read": many("already_read_count"), "wanted": many("want_to_read_count"),
                    "stars": [many(f"ratings_count_{n}") for n in (5, 4, 3, 2, 1)], "first": _first_line(d.get("first_sentence"), language),
                    "themes": themes(str(d["title"]), [str(s) for s in (d.get("subject") or [])[:40]]),
                    "words": fold(" ".join(map(str, [d["title"], own.get("title") or "", d.get("subtitle") or "", *(d.get("author_name") or []), *(d.get("subject") or [])])))})
    return out


def wrote(name: str, authors: list[str]) -> bool:
    """Whether one of these people is who was asked for, whichever way round the name is written."""
    parts = lambda s: set(re.sub(r"[.,]", " ", fold(s)).split())  # noqa: E731
    asked = parts(name)
    return bool(asked) and any(asked <= parts(a) for a in authors)


def _by(name: str) -> str:
    """The question for one author's books. A library may have the name as "Austen, Jane", and Open Library has both J. K. and J.R.R."""
    last, _, first = name.partition(",")
    name = " ".join(re.sub(r'["\\]', " ", f"{first} {last}").split())
    apart = " ".join(name.replace(".", " ").split())
    together = re.sub(r"\b(?:\w )+(?=\w\w)", lambda m: m[0].strip().replace(" ", ".") + ". ", apart)
    ways = dict.fromkeys([apart, together])
    return "author:({})".format(" OR ".join(f'"{w}"' for w in ways))


def explore(text: str, language: str = "en", quick: bool = False, by: bool = False) -> list[dict]:
    """Books by title, author or subject, with what readers gave them. by looks for this author's books alone."""
    text = " ".join(text.split())[:200]
    if not text:
        raise QuireError("Enter a title, an author or a topic.")
    if by:
        mine = [{k: v for k, v in b.items() if k != "words"} for b in _found(_by(text), language, 60, quick=quick) if wrote(text, b["authors"])]
        if mine:
            return sorted(mine, key=lambda b: not b["cover"] and not b["rated"])
        # Open Library may spell the name another way, which the ordinary search gets over.
    asked, out = [w for w in fold(text).split() if len(w) > 2], []
    for b in _found(text, language, quick=quick):
        # It also finds words inside the books themselves, which are rarely what somebody meant.
        named = b.pop("words")
        if sum(w in named for w in asked) * 2 >= len(asked):
            out.append(b)
    # What nobody has read, rated or drawn a cover for is mostly summaries and stray records, so it goes last.
    return sorted(out, key=lambda b: not b["cover"] and not b["rated"])


def liked(b: dict) -> float:
    """A few friends of the author can give a book five stars, so few ratings count for less."""
    return ((b["rating"] or 0) * b["rated"] + 3.7 * 40) / (b["rated"] + 40)


ORDERS = {"rating": lambda b: -liked(b), "read": lambda b: -(b["read"] + b["wanted"]), "new": lambda b: -(b["year"] or 0)}
_THEIRS = {"rating": "rating", "read": "readinglog", "new": "new"}


def passes(b: dict, sift: dict) -> bool:
    """Whether a book is what the filters ask for. One that doesn't say how long or how old it is isn't."""
    def within(have, least, most):
        return not (least or most) or bool(have) and have >= (least or 0) and have <= (most or 99999)
    theme, kind = sift.get("theme"), sift.get("kind")
    return ((not theme or theme in b["themes"]) and (b["rating"] or 0) >= (sift.get("stars") or 0)
            and (not kind or (kind == "fiction") == bool(STORIES & set(b["themes"])))
            and within(b["pages"], sift.get("shortest"), sift.get("longest")) and within(b["year"], sift.get("since"), sift.get("until")))


def browse(text: str, sift: dict, language: str = "en", by: bool = False) -> list[dict]:
    """Books by what they are like, with or without words to look for: {theme, kind, stars, shortest, longest, since, until, order}."""
    theme, order = sift.get("theme"), sift.get("order")
    query = [_by(text[:200]) if by else " ".join(text.split())[:200]] if text.strip() else ["ratings_count:[5 TO *]"]
    if theme:
        query.append(f'subject:"{_SUBJECTS.get(theme, theme.lower())}"')
    if sift.get("kind") and theme not in STORIES:
        query.append("subject:fiction" if sift["kind"] == "fiction" else "-subject:fiction")
    for field, least, most in (("number_of_pages_median", "shortest", "longest"), ("first_publish_year", "since", "until")):
        if sift.get(least) or sift.get(most):
            query.append(f"{field}:[{sift.get(least) or 1} TO {sift.get(most) or '*'}]")
    if language in _LANGUAGES:
        query.append(f"language:{_LANGUAGES[language]}")
    # How many stars isn't asked there, because that question often times out. A longer list is asked for, and sifted here.
    books = _found(" ".join(query), language, 100, _THEIRS.get(order, "" if text.strip() else "rating"), quick=True)
    books = [{k: v for k, v in b.items() if k != "words"} for b in books if b["cover"] and b["authors"] and passes(b, sift | {"theme": ""})]
    return sorted(books, key=ORDERS[order]) if order in ORDERS else books if text.strip() else sorted(books, key=ORDERS["rating"])


def themed(theme: str, language: str = "en") -> list[dict]:
    """The best rated books on a theme. Only its name is sent."""
    spoken = f" language:{_LANGUAGES[language]}" if language in _LANGUAGES else ""
    story = theme in STORIES
    books = _found(f'subject:"{_SUBJECTS.get(theme, theme.lower())}"{"" if story else " -subject:fiction"}{spoken} ratings_count:[5 TO *]', language, 40, "rating")
    books = sorted((b for b in books if b["cover"] and b["authors"]), key=lambda b: (theme not in b["themes"], -liked(b)))
    return [{k: v for k, v in b.items() if k != "words"} for b in books]


def recommended(liked: Iterable[str], language: str = "en") -> tuple[list[list[dict]], list[dict]]:
    """The best rated books for each theme, and those most people looked at this week. Only the names of the themes are sent."""
    def popular():
        keys = [w["key"] for w in _site("/trending/weekly.json?limit=40").get("works") or [] if isinstance(w, dict) and _WORK.fullmatch(str(w.get("key")))]
        books = {b["key"]: b for b in _found(f"key:({' OR '.join(chr(34) + k + chr(34) for k in keys)})", language, 40)} if keys else {}
        return [books[k] for k in keys if k in books and books[k]["cover"] and books[k]["authors"]]

    with ThreadPoolExecutor(5) as pool:
        jobs, out, problem = [*(pool.submit(lambda t: themed(t, language)[:20], t) for t in liked), pool.submit(popular)], [], None
        for job in jobs:
            try:
                out.append([{k: v for k, v in b.items() if k != "words"} for b in job.result()])
            except QuireError as e:
                out.append([])
                problem = e
    if problem:  # part of it would otherwise be all there is until tomorrow
        raise problem
    return out[:-1], out[-1]


def _about(said) -> str:
    said = said.get("value", "") if isinstance(said, dict) else said or ""
    said = re.split(r"\n\s*(?:-{3,}|\(\[source)", str(said))[0]  # after the line come links to other editions
    said = re.sub(r"\[([^\]]+)\](?:\([^)]*\)|\[\d+\])", r"\1", said).replace("**", "")
    return re.sub(r"\*([^*\n]+)\*", r"\1", said).strip()[:8000]


def details(keys: Iterable[str]) -> dict[str, str]:
    """What each of these books is about, or "" where nobody wrote that down. One question for all of them."""
    keys = [k for k in dict.fromkeys(keys) if _WORK.fullmatch(k)][:60]
    if not keys:
        return {}
    got = _site("/api/get_many?" + urllib.parse.urlencode({"keys": json.dumps(keys)})).get("result")
    got = got if isinstance(got, dict) else {}
    return {k: _about(got[k].get("description")) if isinstance(got.get(k), dict) else "" for k in keys}


_SHOPS = {"en": "us", "de": "de", "fr": "fr", "es": "es", "it": "it", "nl": "nl", "pt": "pt", "sv": "se", "da": "dk", "no": "no", "fi": "fi", "pl": "pl", "cs": "cz", "el": "gr"}
_A_BOOK = re.compile(r"\b(book|novel|novella|memoir|autobiography|biography|manga|play|collection|poem|stories|story)\b", re.I)


def _in_shop(title: str, language: str) -> Iterable[tuple[str, str, str]]:
    got = json.loads(_get("https://itunes.apple.com/search?" + urllib.parse.urlencode(
        {"media": "ebook", "limit": 12, "country": _SHOPS.get(language, "us"), "term": title}), 3_000_000))
    return ((str(b.get("trackName", "")), str(b.get("artistName", "")), str(b.get("description", ""))) for b in got.get("results", []))


def _in_wikipedia(title: str, language: str) -> Iterable[tuple[str, str, str]]:
    got = json.loads(_get(f"https://{language if language in _SHOPS else 'en'}.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "query", "format": "json", "generator": "search", "gsrlimit": 4, "prop": "extracts|description", "exintro": 1, "explaintext": 1,
         "exlimit": 4, "gsrsearch": title}), 3_000_000))
    for page in (got.get("query") or {}).get("pages", {}).values():
        text = str(page.get("extract", ""))
        if _A_BOOK.search(str(page.get("description", "")) or text[:200]) or language != "en":
            yield str(page.get("title", "")), text, text  # whoever wrote it is named in the text


def blurb(title: str, authors: list[str], language: str = "en") -> tuple[str, str]:
    """What a book is about and who says so, for one that Open Library says nothing of: Apple Books, then Wikipedia. ("", "") if neither knows it."""
    people = {match_key(a).split()[-1] for a in authors if match_key(a)}
    if not people:
        return "", ""  # too many books share a title
    problem = None
    for source, look in (("Apple Books", _in_shop), ("Wikipedia", _in_wikipedia)):
        try:
            for name, by, text in look(f"{re.split(r'[:(]', title)[0].strip() or title} {authors[0]}", language):
                if _alike(name, title) and people & set(match_key(by).split()) and len(text) > 80:
                    return _about(text), source
        except (OSError, ValueError, AttributeError, TypeError) as e:
            problem = e
    if problem:
        raise QuireError("The description couldn't be loaded.") from problem
    return "", ""


def readers(title: str, authors: list[str], language: str = "en") -> dict:
    """What readers gave a book somebody has, and what a catalogue says about it, or {} for one that isn't there."""
    name = re.split(r"[:(]", title)[0].strip() or title
    mine, people = match_key(name), {w for a in authors for w in match_key(a).split() if len(w) > 2}
    # Asked as words, it would sooner find summaries and workbooks than the book.
    asked = {"title": name} | ({"author": authors[0]} if authors else {})
    best, close = {}, 0.0
    for b in _found(asked, language, 10, quick=True):
        if people and not people & set(match_key(" ".join(b["authors"])).split()):
            continue
        theirs = (match_key(re.split(r"[:(]", s)[0]) for s in (b["title"], f"{b['title']} {b['subtitle']}"))
        like = max(difflib.SequenceMatcher(None, mine, s).ratio() for s in theirs)
        if like > close and like >= (.9 if people else 1):  # a catalogue may have "Design your life" for "Designing Your Life"
            best, close = b, like
    return {k: best[k] for k in ("key", "rating", "rated", "stars", "year", "pages", "read", "wanted", "first")} if best else {}
