"""PDFs that reflow: a copy of a PDF as a real book, which fits its text to the Kindle's screen."""
from __future__ import annotations

import base64
import uuid

from flask import request

from . import Idea, _copies, _reflow
from ..util import QuireError


class Pdf(Idea):
    key, group = "pdf", "Looking after your books"
    label = "PDFs that reflow"
    what = "Makes a copy of a PDF whose text fits the Kindle's screen. Pages with tables or formulas stay pictures. " \
           "So do scans, unless you use their text."
    off = "Off: a PDF goes to the Kindle as it is, with pages you have to zoom into."
    unproven = "A copy made from a PDF hasn't been read on a real Kindle yet."

    def __init__(self, service):
        super().__init__(service)
        self.read: dict[str, _reflow.Pdf] = {}  # the last PDFs looked at, by checksum

    def routes(self):
        return [("POST", "/<int:book_id>/look", self.look), ("GET", "/<int:book_id>/page/<int:n>", self.page), ("POST", "/<int:book_id>/make",
                                                                                                                self.make)]

    def _file(self, book_id):
        """(path, checksum) of a book's PDF, if a reflowing copy of it makes sense."""
        have = {f["format"]: f for f in self.lib.book(book_id)["formats"]}
        if "pdf" not in have:
            raise QuireError("This book has no PDF.")
        if have["pdf"]["drm"]:
            raise QuireError("This PDF is locked, so Quire can't read it.")
        if any(not f["made"] for k, f in have.items() if k != "pdf"):
            raise QuireError("This book already has a file that reflows. Quire sends that one to your Kindle.")
        return self.lib.file(book_id, "pdf"), _copies.digests(self.lib, book_id, {"pdf"})["pdf"]

    def _analysed(self, path, digest, job=None):
        found = self.read.pop(digest, None) or _reflow.analyse(path, job)
        self.read = dict([*self.read.items(), (digest, found)][-2:])
        return found

    def look(self, book_id):
        path, digest = self._file(book_id)

        def work(job):
            found = self._analysed(path, digest, job).summary()
            job.results = [{"title": "", "ok": True, "message": "", "seen": digest, "kindle": _copies.on_kindle(self.lib, book_id), **found}]
        return self.service.jobs.start("ideas", "pdflook", "Reading a PDF", 1, work)

    def page(self, book_id, n):
        path, digest = self._file(book_id)
        found = self.read.get(digest)
        if found is None:
            raise QuireError("Quire has put this PDF away. Close this window and open it again.")
        picture = base64.b64encode(_reflow.page_picture(path, n)).decode()
        page = found.pages[n - 1]
        return {"n": n, "kind": page.kind, "reason": page.reason, "picture": f"data:image/jpeg;base64,{picture}", "text": _reflow.words_of(found,
                                                                                                                                           page)}

    def make(self, book_id):
        path, digest = self._file(book_id)
        asked = request.get_json(silent=True) or {}
        kinds = asked.get("kinds") or {}
        if asked.get("seen") != digest:
            raise QuireError("This PDF has changed since you looked. Open it again.")
        if not isinstance(kinds, dict) or not all(str(n).isdigit() and k in ("text", "picture") for n, k in kinds.items()):
            raise QuireError("Quire didn't understand which pages to change.")
        kinds = {int(n): k for n, k in kinds.items()}

        def work(job):
            tmp = self.service.cache / f"{uuid.uuid4().hex}.reflow"
            try:
                made = _reflow.write(self._analysed(path, digest, job), path, kinds, self.lib.meta(book_id), tmp, job)
                self._file(book_id)  # the book may have been deleted, or given a better file, meanwhile
                stale = {f["format"] for f in self.lib.book(book_id)["formats"] if f["made"] and f["format"] != "pdf"}
                _copies.put(self.lib, book_id, [(tmp, "epub", False, True)], stale)
            finally:
                tmp.unlink(missing_ok=True)
            job.results = [{"title": "", "ok": True, "message": "", **made}]
            self.service.study()
        return self.service.jobs.start("ideas", "pdfmake", "Making a reflowing copy", 1, work)
