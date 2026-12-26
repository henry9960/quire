"""Putting a new file in the place of one a book has, so that nothing is lost when it fails."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
from pathlib import Path

from ..util import QuireError, sha256_file

# Both halves of these pairs are real words, so finding one says nothing.
LEFT, RIGHT = "of in to and on at for from by is was with that all".split(), "the and was that with this".split()
# "a part" and "apart" are both fine, so a short word like these never counts as half of a broken one.
def put(lib, book_id: int, new: list[tuple[Path, str, bool, bool]], drop: set[str], then=None) -> list[str]:
    """Give a book new files as (path, format, locked, made by Quire), and move the ones named in `drop` to the trash.
    A new file also replaces the one of its own format. Returns the trash's tokens. Either all of it happens or none, and that goes
    for then(db, tokens) too, which saves whatever belongs with the change. Not for use inside another transaction."""
    tokens, kept = [], []
    with lib._write:  # until the files are back in place as well, when it fails
        try:
            with lib.tx() as db:
                b, folder = lib.book(book_id), lib.folder(book_id)
                rows = [dict(r) for r in db.execute("SELECT * FROM files WHERE book=?", (book_id,))]
                old = [r for r in rows if r["format"] in drop | {n[1] for n in new}]
                if len(old) == len(rows) and not new:
                    raise QuireError("A book needs at least one file.")
                for r in old:
                    token = f"file-{book_id}-{time.time_ns()}"
                    while (lib.trash / token).exists():
                        token = f"file-{book_id}-{time.time_ns()}"
                    (lib.trash / token).mkdir()
                    tokens.append(token)
                    record = {"kind": "file", "uuid": b["uuid"], "title": b["title"], "authors": b["authors"], "files": [r]}
                    (lib.trash / token / "book.json").write_text(json.dumps(record), encoding="utf-8")
                    if (folder / r["name"]).is_file():
                        shutil.copyfile(folder / r["name"], lib.trash / token / r["name"])
                    kept.append((lib.trash / token / r["name"], folder / r["name"]))
                    db.execute("DELETE FROM files WHERE book=? AND format=?", (book_id, r["format"]))
                for path, fmt, drm, made in new:
                    lib.add_format(book_id, path, fmt, drm, made)
                if then:
                    then(db, tokens)
        except BaseException as e:
            safe = True
            for spare, place in kept:  # the catalogue goes back by itself, the files don't
                try:
                    if spare.is_file() and (not place.is_file() or sha256_file(place) != sha256_file(spare)):
                        os.replace(spare, place)  # moved, since the disk may be full
                except OSError:
                    safe = False
            for token in tokens if safe else ():
                shutil.rmtree(lib.trash / token, ignore_errors=True)
            if isinstance(e, (OSError, sqlite3.Error)):
                why = getattr(e, "strerror", None) or e
                raise QuireError(f"The files couldn't be changed ({why}). " + (
                    "Nothing was lost." if safe else "The old file is in Quire's trash.")) from e
            raise
    names = {f["name"] for f in lib.book(book_id)["formats"]}
    for _, place in kept:
        if place.name not in names:
            try:
                place.unlink(missing_ok=True)
            except OSError:
                pass  # open in another program; it's in the trash as well
    return tokens


def digests(lib, book_id: int, fmts) -> dict[str, str]:
    return {f: d for f, d in lib.db.execute("SELECT format, sha256 FROM files WHERE book=?", (book_id,)) if f in fmts}


def on_kindle(lib, book_id: int) -> bool:
    """Whether the book has been on a Kindle, as far as Quire knows without asking one."""
    return bool(lib.kindle(book_id)) or bool(lib.db.execute("SELECT 1 FROM clippings WHERE book=? LIMIT 1", (book_id,)).fetchone())


