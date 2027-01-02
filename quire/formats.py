"""Recognise book files and read their metadata."""
from __future__ import annotations

import re
import struct
import threading
import zipfile
from pathlib import Path

from lxml import etree

from . import mend
from .epub import Epub, clean_date
from .images import normalise_cover, sniff_image, to_jpeg
from .meta import Meta
from .mobi_read import MobiFile
from .text import looks_utf16
from .util import BOOK_EXTS, QuireError, guarded, isbn_clean, local, parse_xml, split_authors, text_of, zip_read

KINDLE_FORMATS = {"azw3", "azw", "mobi", "prc", "kfx"}
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")
_pdf_lock = threading.Lock()  # PDFium is not thread-safe


class UnknownFormat(QuireError):
    pass


def detect(path: str | Path) -> str:
    """Work out the format from the contents first, the extension second."""
    with guarded("This file is damaged and can't be opened."):
        return _detect(path)


def _detect(path: str | Path) -> str:
    path = Path(path)
    ext = path.suffix.lower().lstrip(".")
    with open(path, "rb") as f:
        head = f.read(4096)
    if not head:
        raise UnknownFormat("This file is empty.")
    if head[60:68] in (b"BOOKMOBI", b"TEXtREAd"):
        return ext if ext in ("azw3", "azw", "mobi", "prc") else "mobi"
    if head[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
        except (zipfile.BadZipFile, OSError, ValueError, struct.error, NotImplementedError) as e:
            if ext in ("epub", "zip", "") and mend.salvage(path):  # cut short, but there are pages in it
                return "epub"
            raise UnknownFormat("This file is damaged and can't be opened.") from e
        lower = {n.lower() for n in names}
        if "meta-inf/container.xml" in lower or any(n.endswith(".opf") for n in lower):
            return "epub"
        if "word/document.xml" in lower:
            return "docx"
        pics = sum(n.endswith(IMAGE_EXTS) for n in lower)
        if ext == "cbz" or (ext == "zip" and pics and pics >= len([n for n in lower if not n.endswith("/")]) * 0.8):
            return "cbz"
        if ext == "epub" and any(n.endswith(mend.PAGES) for n in lower):
            return "epub"  # its package file is gone, which Quire can make again
        if any(n.endswith(".fb2") for n in lower) and len(names) == 1:
            raise UnknownFormat("This is a zipped FB2 book. Unzip it, then add the .fb2 file.")
        raise UnknownFormat("This zip file doesn't contain a book Quire recognises.")
    if (head[:4] == b"CONT" and b"\0" in head[4:10]) or head[:8] == b"\xeaDRMION\xee":
        return "kfx"
    if b"%PDF-" in head[:1024]:
        return "pdf"
    if b"<FictionBook" in head.replace(b"\0", b"") or (ext == "fb2" and head.lstrip(b"\xef\xbb\xbf \r\n\t")[:1] == b"<"):
        return "fb2"
    if ext in ("html", "htm", "xhtml"):
        return "html"
    if ext in ("txt", "text", "md"):
        if b"\0" in head and not looks_utf16(head):
            raise UnknownFormat("This file isn't plain text.")
        return "txt"
    if ext in BOOK_EXTS:
        raise UnknownFormat(f"This file is damaged: it is named .{ext}, but its contents are something else.")
    raise UnknownFormat("Quire doesn't recognise this file type.")


def read(path: str | Path, fmt: str | None = None, name: str | None = None, title_first: bool = False) -> Meta:
    """Metadata for any supported file. Falls back to the file name for title and author.

    `title_first` settles which half of 'Jane Doe - John Smith' is the title.
    """
    with guarded("This file is damaged, so its details can't be read."):
        return _read(path, fmt, name, title_first)


def _read(path, fmt, name, title_first) -> Meta:
    path = Path(path)
    fmt = fmt or detect(path)
    if fmt == "epub":
        with Epub(path) as book:
            m = book.metadata()
            if book.missing:
                m.problem = f"This file is incomplete: {book.missing} {'part' if book.missing == 1 else 'parts'} of the book {'is' if book.missing == 1 else 'are'} missing from it"
            book.check()
            if book.cut:
                m.problem = "This file was cut short or is damaged, so the end of the book may be missing. Another copy may be better"
            elif text := sum(i.href in book.hurt for i in book.spine):
                m.problem = ". ".join(filter(None, [m.problem, f"This file is damaged: {text} {'chapter' if text == 1 else 'chapters'} "
                                                    "may lack some of the text. Another copy of the book may be better"]))
    elif fmt in ("azw3", "azw", "mobi", "prc"):
        m = MobiFile(path).metadata()
    elif fmt == "kfx":
        with open(path, "rb") as f:
            m = Meta(drm=f.read(8) == b"\xeaDRMION\xee")
    else:
        m = {"pdf": _pdf, "docx": _docx, "fb2": _fb2, "cbz": _cbz, "html": _html}.get(fmt, lambda p: Meta())(path)
    m.title = " ".join(m.title.split())
    m.authors = [a for name_ in m.authors for a in split_authors(name_, listed=True)]
    if not m.title or _useless_title(m.title, fmt):
        guess = guess_from_name(Path(name or path.name).stem, title_first)
        m.title, m.guessed = guess.title, True
        m.authors = m.authors or guess.authors
        if guess.series and not m.series:
            m.series, m.series_index = guess.series, guess.series_index
    return m


def _useless_title(title: str, fmt: str) -> bool:
    return bool(re.match(r"^(untitled.*|unknown|document\d*|microsoft word - .*|.*\.(docx?|indd|qxd|pdf|tex|dvi))$",
                         title, re.I)) and fmt in ("pdf", "docx", "html")


def guess_from_name(stem: str, title_first: bool = False) -> Meta:
    """'Author - Series 02 - Title', 'Title - Author' and similar."""
    stem = re.sub(r"\s*\[q[0-9a-f]{8}\]", "", stem)
    stem = re.sub(r"_[0-9A-Z]{32}$|_B[0-9A-Z]{9}$|-asin_.*$", "", stem)
    stem = " ".join(stem.replace("_", " ").split())
    # 'Title (Author, Author) (site.org, site.com)', the way download sites name files
    if site := re.search(r"\s*\((?:[\w-]+(?:\.[\w-]+)+(?:,\s*)?|z-?library(?:,\s*)?)+\)$", stem, re.I):
        stem = stem[:site.start()]
        by = re.search(r"\s*\(([^()]*[^()\d\s][^()]*)\)$", stem)
        if by and by.start():
            shown = re.sub(r",?\s*\betc\.?$", "", by[1])
            each = [n.strip() for n in shown.split(",")]  # but in 'Quill, Ada' the comma turns one name round
            names = each if all(" " in n for n in each) else split_authors(shown)
            return Meta(title=stem[:by.start()], authors=[n.title() if n.islower() else n for n in names])
    parts = [p.strip() for p in re.split(r"\s+[-–—]\s+", stem) if p.strip()]
    if len(parts) == 3:
        s = re.match(r"^(.*?)[\s#\[]*(\d+(?:\.\d+)?)\]?$", parts[1].strip("[]"))
        if s and s.group(1):
            return Meta(title=parts[2], authors=split_authors(parts[0]), series=s.group(1).strip(" ["),
                        series_index=float(s.group(2)))
    if len(parts) == 2:
        a, b = parts
        # A name looks like two to four capitalised words, or 'Last, First'.
        def namely(t):
            words = t.replace(",", " ").split()
            return 2 <= len(words) <= 4 and all(w[:1].isupper() or w in ("de", "van", "von", "la", "le") for w in words) \
                and not re.match(r"(the|a|an)\b", t, re.I) and not re.search(r"\d", t)
        if namely(b) and (title_first or not namely(a) or "," in b):
            return Meta(title=a, authors=split_authors(b))
        if namely(a):
            return Meta(title=b, authors=split_authors(a))
    return Meta(title=stem or "Untitled")


def _pdf(path: Path) -> Meta:
    import pypdfium2 as pdfium
    m = Meta()
    with _pdf_lock:
        try:
            doc = pdfium.PdfDocument(str(path))
        except pdfium.PdfiumError as e:
            if "password" in str(e).lower():
                m.drm = True
                return m
            raise QuireError("This PDF is damaged and can't be opened.") from e
        try:
            info = doc.get_metadata_dict()
            m.title = (info.get("Title") or "").strip()
            m.authors = split_authors(info.get("Author") or "")
            m.tags = [t.strip() for t in re.split(r"[;,]", info.get("Keywords") or "") if t.strip()][:12]
            if len(doc):
                page = doc[0]
                w, h = page.get_size()
                scale = min(1200 / max(w, 1), 1800 / max(h, 1), 4)
                image = page.render(scale=scale).to_pil().convert("RGB")
                import io
                out = io.BytesIO()
                image.save(out, "JPEG", quality=85)
                m.cover = out.getvalue()
        except (pdfium.PdfiumError, ValueError, OSError):
            pass  # A PDF that opens but won't render still belongs in the library.
        finally:
            doc.close()
    return m


def _docx(path: Path) -> Meta:
    m = Meta()
    with zipfile.ZipFile(path) as z:
        if "docProps/core.xml" in z.namelist():
            try:
                for el in parse_xml(zip_read(z, "docProps/core.xml", 5 << 20)):
                    name, text = local(el), text_of(el)
                    if name == "title":
                        m.title = text
                    elif name == "creator":
                        m.authors = split_authors(text)
                    elif name == "description":
                        m.description = text
                    elif name == "keywords":
                        m.tags = [t.strip() for t in re.split(r"[;,]", text) if t.strip()]
                    elif name == "language":
                        m.language = text
            except (etree.XMLSyntaxError, ValueError, zipfile.BadZipFile):
                pass
    return m


def _fb2(path: Path) -> Meta:
    import base64
    import binascii
    m = Meta()
    try:
        root = parse_xml(path.read_bytes())
    except (etree.XMLSyntaxError, ValueError) as e:
        raise QuireError("This FB2 file is damaged.") from e
    info = next((e for e in root.iter() if local(e) == "title-info"), None)
    cover_id = None
    for el in info if info is not None else ():
        name = local(el)
        if name == "book-title":
            m.title = text_of(el)
        elif name == "author":
            parts = {local(c): text_of(c) for c in el}
            full = " ".join(parts.get(k, "") for k in ("first-name", "middle-name", "last-name")).split()
            m.authors.append(" ".join(full) or parts.get("nickname", ""))
        elif name == "genre":
            m.tags.append(text_of(el).replace("_", " "))
        elif name == "annotation":
            m.description = "\n\n".join(text_of(p) for p in el) or text_of(el)
        elif name == "lang":
            m.language = text_of(el)
        elif name == "date":
            m.pubdate = clean_date(el.get("value") or text_of(el))
        elif name == "sequence" and el.get("name"):
            m.series = el.get("name")
            try:
                m.series_index = float(el.get("number") or "")
            except ValueError:
                pass
        elif name == "coverpage":
            image = next((e for e in el.iter() if local(e) == "image"), None)
            if image is not None:
                cover_id = next((v.lstrip("#") for k, v in image.attrib.items() if k.endswith("href")), None)
    if cover_id:
        for el in root.iter():
            if local(el) == "binary" and el.get("id") == cover_id:
                try:
                    m.cover = normalise_cover(base64.b64decode("".join(el.itertext())))
                except (binascii.Error, ValueError):
                    pass
    m.authors = [a for a in m.authors if a]
    return m


def natural_key(name: str):
    return [(0, int(p), "") if p.isdigit() else (1, 0, p.casefold()) for p in re.split(r"(\d+)", name) if p]


def comic_pages(z: zipfile.ZipFile) -> list[str]:
    return sorted((n for n in z.namelist() if n.lower().endswith(IMAGE_EXTS)
                   and not n.startswith("__MACOSX") and not n.rsplit("/", 1)[-1].startswith(".")), key=_page_order)


def _page_order(name: str):
    folder, _, file = name.rpartition("/")
    return natural_key(folder), not file.lower().startswith("cover"), natural_key(file)


def _cbz(path: Path) -> Meta:
    m = Meta()
    with zipfile.ZipFile(path) as z:
        info = next((n for n in z.namelist() if n.lower().endswith("comicinfo.xml")), None)
        if info and z.getinfo(info).file_size < 5_000_000:
            try:
                tags = {local(e): text_of(e) for e in parse_xml(z.read(info)) if local(e)}
                m.title = tags.get("Title") or " ".join(filter(None, (tags.get("Series"), tags.get("Number"))))
                m.series, m.publisher = tags.get("Series", ""), tags.get("Publisher", "")
                m.authors = split_authors((tags.get("Writer") or "").replace(",", ";"))
                m.description, m.language = tags.get("Summary", ""), tags.get("LanguageISO", "")
                try:
                    m.series_index = float(tags.get("Number") or "")
                except ValueError:
                    pass
            except (etree.XMLSyntaxError, ValueError):
                pass
        pages = comic_pages(z)
        if pages and z.getinfo(pages[0]).file_size < 100_000_000:
            data = z.read(pages[0])
            m.cover = normalise_cover(data) if sniff_image(data) else to_jpeg(data)
    return m


def _html(path: Path) -> Meta:
    from .epub import parse_html
    m = Meta()
    with open(path, "rb") as f:
        root = parse_html(f.read(20_000_000))
    title = next((e for e in root.iter() if local(e) == "title"), None)
    m.title = text_of(title) if title is not None else ""
    m.language = (root.get("lang") or root.get("{http://www.w3.org/XML/1998/namespace}lang") or "").strip()
    for el in root.iter():
        if local(el) == "meta":
            name, value = (el.get("name") or "").lower(), el.get("content") or ""
            if name in ("author", "dc.creator"):
                m.authors += split_authors(value)
            elif name in ("description", "dc.description"):
                m.description = value
            elif name == "isbn" and isbn_clean(value):
                m.identifiers["isbn"] = isbn_clean(value)
    return m
