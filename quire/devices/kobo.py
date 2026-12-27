"""What a Kobo remembers about its books: highlights, notes and how far each was read. Kindles don't come through here.

A Kobo keeps this in one database, which nobody has documented officially. So a copy of it is read, never the file on the
reader, and anything that isn't as expected is left out."""
from __future__ import annotations

import hashlib
import shutil
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

from ..clippings import Clipping

ONBOARD = "file:///mnt/onboard/"  # what the Kobo itself calls the drive that shows up when it is plugged in


@dataclass
class Mark(Clipping):
    ident: str = ""  # the Kobo's own name for it, so that the same one isn't saved twice after the title was changed

    @property
    def key(self) -> str:
        return hashlib.sha256("\x1f".join(("kobo", self.ident, self.kind, self.text)).encode()).hexdigest()


@dataclass
class Remembered:
    marks: list[tuple[str | None, Mark]] = field(default_factory=list)  # (the file it is in, as DeviceFile.id names it, or None for a book from Kobo's shop, the mark)
    places: dict[str, tuple[float, str]] = field(default_factory=dict)  # {file: (percent, when it was last open)}


def _file(ident: str | None) -> str | None:
    ident = (ident or "").split("!!")[0].split("#(")[0]
    return unquote(ident[len(ONBOARD):]) if ident.startswith(ONBOARD) else None


def _when(text) -> str:
    text = str(text or "").strip().replace(" ", "T")[:19]
    return f"{text}Z" if len(text) == 19 and text[:4].isdigit() else ""


def remembered(root: Path) -> Remembered:
    out, real = Remembered(), root / ".kobo" / "KoboReader.sqlite"
    if not real.is_file():
        return out
    with tempfile.TemporaryDirectory(prefix="quire-") as tmp:
        for end in ("", "-wal"):  # the newest changes may still be in the second file
            if (beside := real.with_name(real.name + end)).is_file():
                shutil.copyfile(beside, Path(tmp) / f"kobo.sqlite{end}")
        try:
            with closing(sqlite3.connect(Path(tmp) / "kobo.sqlite")) as db:
                db.row_factory = sqlite3.Row
                _read(db, out)
        except sqlite3.Error:
            pass  # a newer Kobo that keeps things differently: its books still work
    return out


def _read(db: sqlite3.Connection, out: Remembered) -> None:
    has = {table: {r[1] for r in db.execute(f"PRAGMA table_info({table})")} for table in ("content", "Bookmark")}
    if not {"ContentID", "ContentType"} <= has["content"]:
        return
    pick = lambda table, *names: ", ".join(n if n in has[table] else f"NULL AS {n}" for n in names)  # noqa: E731
    books = {}
    for r in db.execute(f"SELECT {pick('content', 'ContentID', 'Title', 'BookTitle', 'Attribution', '___PercentRead', 'ReadStatus', 'DateLastRead')} "
                        "FROM content WHERE CAST(ContentType AS TEXT)='6'"):
        books[r["ContentID"]] = (str(r["Title"] or r["BookTitle"] or ""), str(r["Attribution"] or ""))
        file, when, done = _file(r["ContentID"]), _when(r["DateLastRead"]), r["ReadStatus"] in (2, "2")
        percent = 100.0 if done else r["___PercentRead"]
        if file and when and isinstance(percent, (int, float)) and 0 <= percent <= 100 and (percent or r["ReadStatus"] not in (0, "0", None)):
            out.places[file] = (float(percent), when)
    if not {"VolumeID", "Text"} <= has["Bookmark"]:
        return
    # Where each chapter begins and how long it is, as shares of the whole book.
    chapters = {r["ContentID"]: (r["___FileOffset"] or 0, r["___FileSize"] or 0) for r in db.execute(
        f"SELECT {pick('content', 'ContentID', '___FileOffset', '___FileSize')} FROM content WHERE CAST(ContentType AS TEXT)<>'6'")}
    for r in db.execute(f"SELECT {pick('Bookmark', 'BookmarkID', 'VolumeID', 'ContentID', 'Text', 'Annotation', 'DateCreated', 'ChapterProgress', 'Hidden')} FROM Bookmark"):
        text, note = str(r["Text"] or "").strip(), str(r["Annotation"] or "").strip()
        if str(r["Hidden"]).lower() in ("1", "true") or not (text or note):
            continue
        title, author = books.get(r["VolumeID"], ("", ""))
        if not title:
            title = Path(_file(r["VolumeID"]) or "").stem or "Unknown book"
        start, size = chapters.get(r["ContentID"], (0, 0))
        try:
            # A Kobo has no locations. This is how far into the book it is, in hundredths of a percent, which only puts them in order.
            place = f"~{round(100 * (float(start) + float(size) * float(r['ChapterProgress'] or 0)))}"
        except (TypeError, ValueError):
            place = ""
        for kind, words in (("highlight", text), ("note", note)):
            if words:
                out.marks.append((_file(r["VolumeID"]), Mark(title, author, kind, "", place, _when(r["DateCreated"]), words, str(r["BookmarkID"] or ""))))
