"""Parse the Kindle's 'My Clippings.txt'."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass


@dataclass
class Clipping:
    title: str
    author: str
    kind: str  # highlight, note, bookmark or other
    page: str
    location: str
    made: str
    text: str

    @property
    def key(self) -> str:
        blob = "\x1f".join((self.title, self.author, self.kind, self.page, self.location, self.text))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# The Kindle writes this file in its interface language.
KINDS = [
    ("note", r"\bnote\b(?! \d)|\bnota\b|notiz|notitie|notering|anteckning|заметка|メモ|笔记|筆記"),
    ("bookmark", r"bookmark|lesezeichen|signet|marcador|segnalibro|bladwijzer|bokmärke|закладка|ブックマーク|书签|書籤"),
    ("highlight", r"highlight|markierung|surlignement|subrayado|destaque|evidenziazione|markering|överstrykning|выделен|выделени"
                  r"|ハイライト|标注|標註"),
]
_RANGE = r"(\d+(?:\s*[-–]\s*\d+)?)"
_PAGE = re.compile(r"(?:page|seite|página|pagina|sida|sidan|страниц\w*)\s+" + _RANGE + r"|" + _RANGE + r"\s*ページ|第\s*"
                   + _RANGE + r"\s*[页頁]", re.I)
_PAGE_ROMAN = re.compile(r"\bpage\s+([ivxlcdm]+)\b", re.I)
_LOC = re.compile(r"(?:loc(?:ation|\.)?|position|posición|posição|posizione|locatie|plats|emplacement|"
                  r"мест\w*|позици\w*|位置(?:\s*(?:No\.|#))?|#)\s*" + _RANGE, re.I)


def parse(data: bytes) -> list[Clipping]:
    from .text import decode_text
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = decode_text(data)
    else:  # entry by entry, so that one damaged entry can't garble the rest
        text = "==========".join(decode_text(part) for part in data.split(b"=========="))
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out = []
    for block in re.split(r"^={6,}\s*$", text, flags=re.M):
        lines = [ln.strip("\ufeff\u200b") for ln in block.strip("\n").split("\n")]
        while lines and not lines[0].strip():
            lines.pop(0)
        if len(lines) < 2 or not lines[1].lstrip().startswith("-"):
            continue
        title, author = split_heading(lines[0].strip())
        info = lines[1].strip().lstrip("- ").strip()
        # The kind is named before the date, which comes last.
        lead = "|".join(info.split("|")[:-1]) or info
        kind = next((k for k, p in KINDS if re.search(p, lead, re.I)), "other")
        page = _PAGE.search(info) or _PAGE_ROMAN.search(info)
        loc = _LOC.search(info)
        made = info.split("|")[-1].strip() if "|" in info else ""
        pick = lambda m: re.sub(r"\s*[-–]\s*", "-", next((g for g in m.groups() if g), "")) if m else ""  # noqa: E731
        out.append(Clipping(title, author, kind, pick(page), pick(loc), made, "\n".join(lines[2:]).strip()))
    return out


def split_heading(line: str) -> tuple[str, str]:
    """'Title (Series) (Last, First)' to title and author, allowing brackets inside the name."""
    if line.endswith(")"):
        depth = 0
        for i in range(len(line) - 1, -1, -1):
            depth += (line[i] == ")") - (line[i] == "(")
            if depth == 0:
                if i > 0:
                    return line[:i].strip(), line[i + 1:-1].strip()
                break
    m = re.match(r"^(.*\S)\s+-\s+(\S.*)$", line)
    return (m.group(1), m.group(2)) if m else (line, "")


def _range(c: dict) -> tuple[int, int]:
    """The first and last location, or page, of a highlight or note."""
    found = [int(n) for n in re.findall(r"\d+", c["location"] or c["page"] or "")]
    if len(found) > 1 and len(str(found[1])) < len(str(found[0])):  # "1201-3" means 1201 to 1203
        found[1] = int(str(found[0])[:-len(str(found[1]))] + str(found[1]))
    return (found[0], found[-1]) if found else (0, 0)


def paired(rows: list[dict]) -> list[dict]:
    """Highlights of one book in order, each with the note written on it as "note" ("" without one), and every note on it as "notes".
    The Kindle files a note separately, at the last location of what was highlighted. A note on its own has text ""."""
    marks = [{**c, "note": "", "note_id": None, "notes": [], "at": _range(c)} for c in rows if c["kind"] == "highlight" and c["text"]]
    own = {m["key"] + ":note": m for m in marks if m.get("key")}  # one written in Quire says whose it is
    for n in (c for c in rows if c["kind"] == "note" and c["text"]):
        at = _range(n)[0]
        fits = [m for m in marks if m["at"][0] <= at <= m["at"][1]] if re.search(r"\d", n["location"] or n["page"] or "") else []  # the first words of a book are at 0
        # The latest version of a note is the one that counts, because the Kindle adds edited notes again.
        # Several highlights can share a place on a Kobo. There a note comes right after its highlight, with the same time.
        best = own.get(n.get("key")) or min(fits, key=lambda m: (abs(m["at"][1] - at), m["at"][1] - m["at"][0], m.get("made") != n.get("made"), abs(n["id"] - m["id"])), default=None)
        if best:
            best.update(note=n["text"], note_id=n["id"])
            best["notes"].append({"id": n["id"], "text": n["text"]})
        else:
            marks.append({**n, "text": "", "note": n["text"], "note_id": n["id"], "notes": [], "at": _range(n)})
    return sorted(marks, key=lambda m: m["at"])


def joined(rows: list[dict]) -> list[dict]:
    """The same rows, for showing a highlight and its notes as one: a highlight has its "notes", and each of those says which one it is "on"."""
    books: dict = {}
    for c in rows:
        books.setdefault(c["book"] or (c["title"], c["author"]), []).append(c)
    notes = {m["id"]: m["notes"] for own in books.values() for m in paired(own) if m["notes"]}
    on = {n["id"]: i for i, several in notes.items() for n in several}
    return [{**c, "notes": notes.get(c["id"], []), "on": on.get(c["id"])} for c in rows]


def to_markdown(items: list[dict]) -> str:
    """Highlights grouped by book, as Markdown."""
    out, current = [], None
    for c in joined(items):
        if c["kind"] == "bookmark" or not c["text"] or c["on"]:
            continue
        if (c["title"], c["author"]) != current:
            current = (c["title"], c["author"])
            out.append(f"\n## {c['title']}" + (f"\n\nby {c['author']}" if c["author"] else "") + "\n")
        where = f"page {c['page']}" if c["page"] else f"location {c['location']}" if c["location"] and c["location"][0] != "~" else ""
        body = "\n".join("> " + ln if c["kind"] == "highlight" else ln for ln in c["text"].split("\n"))
        note = "" if c["kind"] == "highlight" else "**Note:** "
        body += "".join(f"\n\n**Note:** {n['text']}" for n in c["notes"])
        out.append(f"{note}{body}\n" + (f"\n({where})\n" if where else ""))
    return "# Highlights\n" + "\n".join(out)
