"""Which copy is better? Two files of the same book side by side, in plain words."""
from __future__ import annotations

from flask import request

from . import Idea, _copies
from ..util import QuireError


class Compare(Idea):
    key, group = "compare", "Looking after your books"
    label = "Which copy is better?"
    what = "Compares two copies of a book for missing chapters, scanning errors, pictures and wording, and says which to keep."
    off = "Off: you'd have to open both copies and look for yourself."
    default = True

    def __init__(self, service):
        super().__init__(service)
        self.chosen = _copies.Chosen(service.uploads)

    def routes(self):
        return [("POST", "/<int:a>/with/<int:b>", self.two), ("POST", "/<int:a>/file", self.file)]

    def two(self, a, b):
        if a == b:
            raise QuireError("Choose two different books to compare.")
        books = [self.lib.book(i) for i in (a, b)]

        def work(job):
            copies = [_copies.of_book(self.service, i, name) for i, name in ((a, "The first copy"), (b, "The second copy"))]
            report = _copies.compare(*copies)
            for side, book in zip("ab", books):
                report[side] |= {"title": book["title"], "book": book["id"], "added": book["added"], "formats": [f["format"]
                                                                                                                 for f in book["formats"]]}
            job.results = [{"title": "", "ok": True, "message": "", "report": report}]
        return self.service.jobs.start("ideas", "compare", "Comparing two copies", 1, work)

    def file(self, a):
        book = self.lib.book(a)
        token, path, filename = self.chosen.take(request.files.get("file"))

        def work(job):
            try:
                other, fmt = _copies.of_file(path, filename, "The file you chose")
                report = _copies.compare(_copies.of_book(self.service, a, "Your copy"), other)
                report["a"] |= {"title": book["title"], "book": a, "added": book["added"], "formats": [f["format"] for f in book["formats"]]}
                report["b"] |= {"title": filename, "formats": [fmt]}
                job.results = [{"title": "", "ok": True, "message": "", "report": report}]
            finally:
                self.chosen.drop(token)
        return self.service.jobs.start("ideas", "compare", "Comparing two copies", 1, work, lambda: self.chosen.drop(token))
