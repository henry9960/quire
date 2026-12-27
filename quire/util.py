"""Small helpers shared by every module."""
from __future__ import annotations

import hashlib
import logging
import os
import re
import struct
import unicodedata
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path
from xml.etree import ElementTree

from lxml import etree

from .text import decode_page, drop_bad_references, expand_entities

BOOK_EXTS = ("epub", "azw3", "azw", "kfx", "mobi", "prc", "pdf", "cbz", "fb2", "docx", "txt", "html", "htm")

_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(10)), *(f"lpt{i}" for i in range(10))}


class QuireError(Exception):
    """An error whose message is written for the person using the app."""


def from_env(name: str, normal: float, least: float, most: float) -> float:
    """A number from an environment variable, kept within reason. Anything else counts as not set."""
    try:
        return min(most, max(least, float(os.environ[name])))
    except (KeyError, ValueError):
        return normal


def safe_name(text: str, limit: int = 80, fallback: str = "Untitled") -> str:
    """Turn any text into one legal Windows/FAT32 path component."""
    text = unicodedata.normalize("NFC", text or "")
    text = "".join(" " if unicodedata.category(c).startswith("C") else c for c in text)
    text = re.sub(r'[<>:"/\\|?*]', "_", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    # Limit by UTF-16 units, which is what Windows path limits count.
    while len(text.encode("utf-16-le")) // 2 > limit:
        text = text[:-1]
    text = text.strip(" .")
    if not text:
        return fallback
    if text.split(".")[0].strip().lower() in _RESERVED:
        text = "_" + text
    return text


_PLAIN = str.maketrans("\u2018\u2019\u201a\u201b\u2032\u201c\u201d\u201e\u201f\u2033\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "'''''\"\"\"\"\"-------")


def fold(text: str | None) -> str:
    """Lower-case, straighten quotes and strip accents so that 'Bronte' finds 'Brontë'.

    Only accents on Latin, Greek and Cyrillic letters go. In other scripts marks change the word.
    """
    text = unicodedata.normalize("NFKD", (text or "").translate(_PLAIN))
    return unicodedata.normalize("NFC", "".join(c for c in text if not "\u0300" <= c <= "\u036f")).casefold()


def match_key(text: str) -> str:
    """Normalisation used to compare titles and authors: letters, marks and numbers, plus C++ and C#."""
    text = fold(text)
    kept = "".join(c if unicodedata.category(c)[0] in "LMN" or (c in "+#" and i and text[i - 1] not in " -") else
                   "" if c == "'" else " " for i, c in enumerate(text))
    return " ".join(kept.split()) or " ".join(text.split())


def title_sort(title: str) -> str:
    m = re.match(r"^(the|a|an)\s+(.+)$", title.strip(), re.I)
    return f"{m.group(2)}, {m.group(1)}" if m else title.strip()


_SUFFIX = {"jr", "sr", "ii", "iii", "iv", "phd", "md", "esq", "inc", "ltd", "llc"}
_PARTICLES = {"van", "von", "de", "der", "den", "la", "le", "du", "di", "da", "del", "ter", "ten"}


def author_sort(name: str) -> str:
    name = " ".join(name.split())
    if "," in name or " " not in name:
        return name
    parts = name.split(" ")
    suffix = ""
    if len(parts) > 2 and parts[-1].lower().strip(".") in _SUFFIX:
        suffix = " " + parts.pop()
    cut = len(parts) - 1
    while cut > 1 and parts[cut - 1].lower() in _PARTICLES and parts[cut - 1].islower():
        cut -= 1
    return f"{' '.join(parts[cut:])}, {' '.join(parts[:cut])}{suffix}"


def split_authors(text: str, listed: bool = False) -> list[str]:
    """Split one author string into names. 'Le Guin, Ursula K.' stays one name.

    `listed` means the book already gave its authors one by one, so only clear separators count.
    """
    out: list[str] = []
    for part in re.split(r" ?[;&] ?" if listed else r" ?(?:[;&]|\band\b) ?", " ".join((text or "")[:5000].split()), flags=re.I):
        part = " ".join(part.split()).strip(",")
        if not part:
            continue
        bits = [b.strip() for b in part.split(",") if b.strip()]
        surname_first = len(bits) == 2 and (
            " " not in bits[0] or " " not in bits[1] or re.search(r"\s[A-Z]\.?$", bits[1])
            or bits[0].split()[0].lower() in _PARTICLES)
        if surname_first:
            suffix = bits[1].lower().strip(".") in _SUFFIX
            out.append(f"{bits[0]} {bits[1]}" if suffix else f"{bits[1]} {bits[0]}")
        elif not listed and len(bits) >= 2 and all(" " in b for b in bits):
            out.extend(bits)
        else:
            out.append(part)
    seen: set[str] = set()
    return [a for a in out if not (match_key(a) in seen or seen.add(match_key(a)))]


_THREE = dict(p.split(":") for p in (
    "eng:en fra:fr fre:fr deu:de ger:de spa:es ita:it por:pt nld:nl dut:nl rus:ru jpn:ja zho:zh chi:zh kor:ko ara:ar heb:he "
    "ell:el gre:el swe:sv dan:da nor:no nob:nb nno:nn fin:fi isl:is ice:is pol:pl ces:cs cze:cs slk:sk slo:sk hun:hu ron:ro "
    "rum:ro bul:bg ukr:uk hrv:hr srp:sr slv:sl tur:tr fas:fa per:fa hin:hi vie:vi tha:th ind:id cat:ca eus:eu baq:eu glg:gl "
    "est:et lav:lv lit:lt gle:ga cym:cy wel:cy lat:la afr:af ben:bn tam:ta tel:te mar:mr urd:ur msa:ms may:ms").split())


def language_tag(tag: str) -> str:
    """'eng' becomes 'en'; two-letter tags such as 'pt-BR' stay as they are."""
    main, dash, rest = (tag or "").strip().replace("_", "-").partition("-")
    return _THREE.get(main.lower(), main) + dash + rest


def sha256_file(path: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def isbn_clean(text: str) -> str | None:
    """Return a checksum-valid ISBN-10/13 found in text, or None."""
    s = re.sub(r"[^0-9Xx]", "", re.sub(r"^\D*isbn\D*", "", text or "", flags=re.I)).upper()
    if len(s) == 13 and s.isdigit():
        if sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(s)) % 10 == 0:
            return s
    if len(s) == 10 and s[:9].isdigit():
        if sum((10 if c == "X" else int(c)) * (10 - i) for i, c in enumerate(s)) % 11 == 0:
            return s
    return None


def xml_parser(recover: bool = True) -> etree.XMLParser:
    """An XML parser that never touches the network or expands external entities."""
    return etree.XMLParser(recover=recover, resolve_entities=False, no_network=True,
                           load_dtd=False, huge_tree=True, remove_comments=False)


class TooComplex(QuireError, ValueError):
    pass


def check_markup(data: bytes) -> bytes:
    """Refuse pages that would take gigabytes to hold once parsed."""
    if data.count(b"<") > 1_000_000:
        raise TooComplex("This book holds a page that is too complex to open safely.")
    return data


def zip_read(z, name: str, limit: int = 64 << 20) -> bytes:
    """Read one zip entry, refusing any that would unpack to more than `limit`."""
    if z.getinfo(name).file_size > limit:
        raise TooComplex("This file unpacks to far more than a book should, so Quire will not open it.")
    return z.read(name)


def beside(folder: Path, text: str) -> Path | None:
    """The file `text` names below `folder`, judged by its words alone.

    Even looking at a network path makes Windows sign in to it, so nothing suspect may reach the disk.
    """
    parts = text.replace("\\", "/").split("/")
    if not text.strip() or ":" in text or "\0" in text or parts[0] == "" or ".." in parts:
        return None
    return folder.joinpath(*parts)


NEWER = etree.LIBXML_VERSION >= (2, 14)  # lxml has a newer libxml2 on a Mac than on Windows, and it reads careless files in another way
# A tag whose last value was never closed, as in <p id="x>. Some parsers take all that follows for the value.
_OPEN_QUOTE = re.compile(r"""(<[^\s<>/!?"'=]+(?:\s+[^\s<>/"'=]+\s*=\s*(?:"[^"<]*"|'[^'<]*'))*+\s+[^\s<>/"'=]+\s*=\s*(["'])(?:(?!\2)[^<>])*+)(?:>(?=(?:(?!\2)[^<])*+<)|(?=<))""")


def too_deep(parser) -> bool:
    """Whether it stopped at 2048 elements inside one another, as libxml2 does from 2.14 on, and dropped the rest."""
    return any(e.type == etree.ErrorTypes.ERR_RESOURCE_LIMIT for e in parser.error_log)


def parse_xml(data: bytes) -> etree._Element:
    check_markup(data)
    data = data.lstrip(b"\x00\r\n\t ")
    try:
        return etree.fromstring(data, xml_parser(recover=False))
    except (etree.XMLSyntaxError, ValueError):  # undo the usual mistakes, then take what can be read
        text = re.sub(r"&(?![#\w]{1,32};)", "&amp;", drop_bad_references(expand_entities(decode_page(data)))).strip()
        text = _OPEN_QUOTE.sub(r"\1\2>", text)
        parser = xml_parser()
        root = etree.fromstring(text.encode("utf-8"), parser)
        if too_deep(parser):
            try:
                root = ElementTree.XML(text, ElementTree.XMLParser(target=etree.TreeBuilder()))
            except ElementTree.ParseError as e:
                raise TooComplex("This book holds a page that is too complex to open safely.") from e
    if root is None:
        raise ValueError("empty XML document")
    return root


def local(el) -> str:
    """Tag name without namespace or prefix; '' for comments and processing instructions."""
    return el.tag.rpartition("}")[2].rpartition(":")[2] if isinstance(el.tag, str) else ""


def namespace(el) -> str:
    """The namespace of a tag, also for a prefix that a careless file never declared."""
    tag = el.tag if isinstance(el.tag, str) else ""
    if tag[:1] == "{":
        return tag[1:].partition("}")[0]
    return {"dc": "http://purl.org/dc/elements/1.1/", "opf": "http://www.idpf.org/2007/opf"}.get(tag.partition(":")[0], "") if ":" in tag else ""


_BLOCKS = {"p", "br", "div", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6", "v", "title", "subtitle", "section",
           "empty-line", "text-author", "dt", "dd", "blockquote"}


def text_of(el) -> str:
    """All the text inside, with a space wherever a line would end."""
    if not len(el):
        return " ".join((el.text or "").split())
    out = []
    for event, node in etree.iterwalk(el, events=("start", "end", "comment", "pi")):
        if event == "start":
            if local(node).lower() in _BLOCKS:
                out.append(" ")
            out.append(node.text or "")
        else:
            if event == "end" and local(node).lower() in _BLOCKS:
                out.append(" ")
            if node is not el:
                out.append(node.tail or "")
    return " ".join("".join(out).split())


@contextmanager
def guarded(message: str):
    """Damaged files make parsers fail in many ways. Report them all in words a person can use."""
    try:
        yield
    except QuireError:
        raise
    except (zipfile.BadZipFile, zlib.error, etree.LxmlError, struct.error, LookupError, ValueError, ArithmeticError, EOFError,
            NotImplementedError, RuntimeError, AttributeError, TypeError, AssertionError) as e:
        logging.getLogger("quire").info("unreadable file", exc_info=True)
        if "password" in str(e).lower():
            raise QuireError("This file is protected with a password, so Quire can't open it.") from e
        raise QuireError(message) from e
    except OSError as e:
        if e.errno != 22:  # an impossible position inside the file, not trouble with the disk
            raise
        raise QuireError(message) from e


def human_size(n: int) -> str:
    size = float(n)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{int(size)} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024
    return ""


def same_place(a: Path, b: Path) -> bool:
    """Whether two paths lead to one thing. A Mac takes other capitals and other ways to write an accent for the same name."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def within(root: Path, child: Path) -> bool:
    try:
        child.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


_BREAKS = re.compile(r"(<br\s*/?>|</?(?:p|div|li|ul)\b[^>]*>|\r?\n)", re.I)
_LEFT_BY = re.compile(r"\W*(?:(?:up|down)loaded|ripped|scanned|e?book provided) (?:by|from)\b.{1,60}", re.I)
_SITES = re.compile(r"z-?lib(?:rary)?\.|\b[1b]-?ok\.|libgen|library genesis|oceanofpdf|stormrg|mobilism|pdfdrive|ebook-?hunter", re.I)


def without_credits(about: str) -> str:
    """A description without the line that whoever passed the file on left in it, such as "Uploaded by [someone]"."""
    parts, cut = _BREAKS.split(about), False
    for i in range(0, len(parts), 2):
        words = re.sub(r"<[^>]*>", "", parts[i]).strip()
        if words and (_LEFT_BY.fullmatch(words) or len(words) < 90 and _SITES.search(words)):
            parts[i], cut = "", True
    if not cut:
        return about
    left = "".join(parts).strip()
    return left if re.sub(r"<[^>]*>|\s|&nbsp;", "", left) else ""
