"""Bedside: three places on the Kindle. A book that goes home comes back open where it was."""
from __future__ import annotations

import json
import logging
import zipfile

from flask import request

from .. import sidecar
from ..devices.base import PROFILES
from ..util import QuireError
from . import Idea

log = logging.getLogger("quire")
PLACES = 3


class Bedside(Idea):
    key, group = "bedside", "While you read"
    label = "Bedside"
    what = "Keeps your Kindle to three books. Bring a fourth and Quire asks which one goes home, with your place kept for when it comes back."
    off = "Off: your Kindle holds as many books as you send."
    unproven = "Opening a returned book at your old place is not yet tried on a real Kindle."

    def __init__(self, service):
        super().__init__(service)
        self.kept = self.lib.private / "bedside"  # the Kindle's own reading records of books that went home

    def routes(self):
        return [("GET", "/<device>", self.view), ("POST", "/<device>/bring", self.bring), ("POST", "/<device>/home", self.home)]

    def view(self, device):
        """Library books on this Kindle, and how many others there are. Only what is certainly in the library can go home."""
        files = [f for f in self.service.device_books(device) if not f["small"]]
        sure = [f for f in files if f["book"] and f["sure"]]
        books = {b["id"]: b for b in self.service.ideas.extras(self.lib.rows({f["book"] for f in sure}))}
        return {"places": PLACES, "others": len(files) - len(sure),
                "books": [{**{k: f[k] for k in ("id", "name", "sent")}, "book": books[f["book"]]} for f in sure if f["book"] in books]}

    def _asked(self) -> tuple[int | None, list[dict]]:
        d = request.get_json(silent=True)
        home = d.get("home") if isinstance(d, dict) else None
        if not isinstance(home, list) or not all(
                isinstance(f, dict) and isinstance(f.get("id"), str) and isinstance(f.get("name"), str) for f in home):
            raise QuireError("The request wasn't understood.")
        return d.get("book"), home

    def bring(self, device):
        """Send a book, then take off the ones the person chose. In that order, so a failed copy never leaves an empty place."""
        book_id, home = self._asked()
        if type(book_id) is not int:
            raise QuireError("Select at least one book first.")
        name, send = self.service._sender(device)
        first = self.service.sync(device) if home else None

        def work(job):
            self._synced(first)
            title = self.service._title(book_id)
            job.step(title)
            found = send(job, book_id)
            said = [found.get("message") or ""]
            for f in home:
                try:
                    said.append(f"{self._home(device, f)} went home")
                except QuireError as e:
                    said.append(f"{f['name']} is still on the Kindle. {e}")
            job.finish(found.get("title", title), True, ". ".join(s.rstrip(".") for s in said if s))
        return self.service.jobs.start("device", "send", f"Sending to {name}", 1, work)

    def home(self, device):
        _, home = self._asked()
        if not home:
            raise QuireError("Select at least one book first.")
        name, _ = self.service._sender(device)
        first = self.service.sync(device)

        def work(job):
            from ..jobs import each
            self._synced(first)
            each(job, home, lambda f: f["name"], lambda f: {
                "title": self._home(device, f), "message": "It is still in your library, with your place and highlights"})
        return self.service.jobs.start("device", "remove", f"Taking books off {name}", len(home), work)

    def _synced(self, job) -> None:
        """Highlights and places have to be in Quire before anything leaves the Kindle. The sync ran just before, in the same queue."""
        if job and job.state != "done":
            raise QuireError(f"Your highlights couldn't be saved first, so nothing was changed. {job.error}".strip())

    def _home(self, device: str, chosen: dict) -> str:
        """Keep the Kindle's reading records of one book, then take it off. Returns its title."""
        call = self.service.devices.call
        files = call(device, self.service._matched, transfer=True)
        f = next((f for f in files if f.id == chosen["id"] and f.name == chosen["name"]), None)
        if f is None:
            raise QuireError("It's no longer there.")
        if not f.book or f.name in self.service.small.names():
            raise QuireError("It isn't in your library, so it stays.")
        book = self.lib.book(f.book)
        here = [x for x in book["formats"] if (self.lib.folder(f.book) / x["name"]).is_file()]
        if not here:
            raise QuireError("Your library has lost its own copy, so it stays.")
        if not any(x["format"] in PROFILES["kindle"] for x in here) and not self.service.source_for({**book, "formats": here}, "azw3"):
            raise QuireError("The copy in your library won't open on a Kindle, so this one couldn't come back. It stays.")
        records = call(device, lambda d: d.sidecars(f), transfer=True)
        head = call(device, lambda d: d.reading(f), transfer=True)[1]
        path = self.kept / f"{f.book}.zip"
        if records and not _older(records, path):  # there may have been two copies of it on the Kindle
            self.kept.mkdir(exist_ok=True)
            tmp = path.with_suffix(".part")
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("about.json", json.dumps({"name": f.name, "length": sidecar.text_length(head), "size": f.size}))
                for name, data in records.items():
                    z.writestr(f"sdr/{name}", data)
            tmp.replace(path)
        call(device, lambda d: d.delete(f.id, f.name), transfer=True)
        return book["title"]

    def sent(self, device_id, book, name, path):
        """A book that went home before is back: give it the records it left with, if they fit this copy and it has none."""
        kept = self.kept / f"{book['id']}.zip"
        if not kept.is_file():
            return
        with zipfile.ZipFile(kept) as z:
            about = json.loads(z.read("about.json"))
            records = {n[4:]: z.read(n) for n in z.namelist() if n.startswith("sdr/")}
        with open(path, "rb") as f:
            length = sidecar.text_length(f.read(sidecar.HEAD))
        # Places are counted from the start of the text, so in a copy with a different text they'd point at the wrong page.
        if about["length"] != length or (length is None and about["size"] != path.stat().st_size):
            log.info("book %s changed since it went home, so it opens at the start", book["id"])
            return

        def put(d):
            f = next((f for f in d.list_books() if f.tag == book["uuid"][:8]), None)
            if not f or d.sidecars(f):
                return False
            was, now = about["name"].rpartition(".")[0], f.name.rpartition(".")[0]  # the records carry the book's file name
            back = {(now + n[len(was):] if n.startswith(was) else n): data for n, data in records.items()}
            d.put_sidecars(f, back)
            return d.sidecars(f) == back
        if self.service.devices.call(device_id, put, transfer=True):
            kept.unlink()  # or they'd go over a newer place another time


def _older(records: dict[str, bytes], kept) -> bool:
    """Whether these were last read before the ones already kept."""
    def read_at(files) -> str:
        return max((p.read_at for p in map(sidecar.place, files) if p), default="")
    if not kept.is_file():
        return False
    try:
        with zipfile.ZipFile(kept) as z:
            before = read_at(z.read(n) for n in z.namelist() if n.startswith("sdr/"))
    except (OSError, zipfile.BadZipFile):
        return False
    return read_at(records.values()) < before
