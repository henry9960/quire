"""A service with a pretend Kindle beside it, for trying the ideas from end to end."""
import re
import struct
import time
import zipfile
from html import escape

from helpers import OPF, png

from quire import sidecar
from quire.devices.manager import DeviceManager
from quire.library import Library
from quire.mobi_read import MobiFile
from quire.service import Service


def story(path, chapters, title="The Lamp Room", author="Ada Quill", language="en"):
    """An EPUB from [(chapter title, [paragraphs])]. A paragraph that starts with < goes in as it is."""
    items = spine = nav = ""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="OEBPS/content.opf"/></rootfiles></container>')
        for i, (name, paras) in enumerate(chapters):
            body = "".join(p if p.startswith("<") else f"<p>{escape(p)}</p>" for p in paras)
            z.writestr(f"OEBPS/ch{i}.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>c</title></head>'
                       f'<body><h1 id="t{i}">{escape(name)}</h1>{body}</body></html>')
            items += f'<item id="ch{i}" href="ch{i}.xhtml" media-type="application/xhtml+xml"/>'
            spine += f'<itemref idref="ch{i}"/>'
            nav += f'<li><a href="ch{i}.xhtml#t{i}">{escape(name)}</a></li>'
        opf = OPF.format(title=escape(title), author=escape(author), items=items, spine=spine).replace(
            "9780141441146", "9780306406157").replace("12345678-1234", f"{abs(hash(title)) % 10 ** 8:08d}-1234").replace("en-GB", language)
        z.writestr("OEBPS/content.opf", re.sub(r'<item id="(css|pic)"[^>]*/>', "", opf))
        z.writestr("OEBPS/nav.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
                   f'<body><nav epub:type="toc"><ol>{nav}</ol></nav></body></html>')
        z.writestr("OEBPS/img/cover.png", png())
    return path


def _text(s):
    b = s.encode()
    return b"\x03\x00" + struct.pack(">H", len(b)) + b


def _named(name, body):
    return b"\xfe" + _text(name)[1:] + body + b"\xff"


def progress_file(last, furthest, when):
    return (sidecar.MAGIC + b"\x02" + struct.pack(">q", 1) + _named("fpr", _text(str(furthest)))
            + _named("lpr", b"\x07\x02" + _text(f"{last}:1:1") + b"\x02" + struct.pack(">q", when)))


class Bench:
    def __init__(self, tmp_path, on=()):
        self.tmp, self.clock, self.at = tmp_path, 1798279647000, 100
        # Never a real device, even when this runs outside pytest, where conftest's guard isn't there.
        lib = Library(tmp_path / "lib")
        self.s = Service(lib, devices=DeviceManager(lambda: lib.setting("folders", []), mtp=False, drives=False))
        self.lib, self.kindle = self.s.lib, tmp_path / "Kindle"
        (self.kindle / "documents").mkdir(parents=True)
        (self.kindle / "system" / "thumbnails").mkdir(parents=True)
        self.lib.set_setting("folders", [str(self.kindle)])
        for i in self.s.ideas.all.values():  # each is tried by itself
            i.ready = i.key in on
        self.s.devices.rescan()
        self.device = self.s.devices.list()[0]["id"]
        self.done()

    def turn(self, key, on):
        """Have one idea at work, or not."""
        self.s.ideas.all[key].ready = on
        if on and self.s.ideas.all[key].studies:
            self.s.study()

    def add(self, path):
        found = self.lib.add_file(path)["book"]
        self.s.study()
        self.done()
        return found

    def done(self, job=None):
        """Wait for all work to finish. Returns the job's results, and fails if it did."""
        end = time.monotonic() + 30
        while any(j["state"] in ("waiting", "running") for j in self.s.jobs.views()):
            assert time.monotonic() < end, "work never finished"
            time.sleep(.01)
        if job:
            assert job.state == "done", job.error
            assert all(r["ok"] for r in job.results), job.results
            return job.results
        return None

    def send(self, *books):
        return self.done(self.s.send(self.device, list(books)))

    def files(self):
        """{name: path} of the books on the Kindle."""
        return {p.name: p for p in (self.kindle / "documents").rglob("*") if p.is_file() and p.suffix != ".txt" and ".sdr" not in str(p.parent)}

    def file_of(self, book):
        tag = f"[q{self.lib.book(book)['uuid'][:8]}]"
        return next(p for n, p in self.files().items() if tag in n)

    def shown(self, path):
        """The marked-up text of a book on the Kindle."""
        f = MobiFile(path)
        return f.raw_text(f.main)[:f.text_end(f.main)].decode("utf-8", "ignore")

    def read_to(self, book, words, furthest=None):
        """Turn to the page that starts with these words (as they stand in the Kindle file), or to a percentage."""
        path = self.file_of(book)
        raw = self.shown(path).encode()
        at = raw.index(words.encode()) if isinstance(words, str) else int(len(raw) * words / 100)
        far = at if furthest is None else int(len(raw) * furthest / 100)
        self.clock += 3_600_000
        beside = path.with_suffix(".sdr")
        beside.mkdir(exist_ok=True)
        (beside / (path.stem + ".azw3f")).write_bytes(progress_file(at, far, self.clock))

    def mark(self, title, author, text, note=None, kind="Highlight"):
        """Highlight something on the Kindle, with a note on it if there is one."""
        self.at += 10
        out = f"{title} ({author})\r\n- Your {kind} on Location {self.at}-{self.at + 2} | Added on Saturday, 26 December 2026 10:00:00\r\n\r\n{text}\r\n==========\r\n"
        if note:
            out += f"{title} ({author})\r\n- Your Note on Location {self.at + 2} | Added on Saturday, 26 December 2026 10:00:10\r\n\r\n{note}\r\n==========\r\n"
        with open(self.kindle / "documents" / "My Clippings.txt", "ab") as f:
            f.write(out.encode())

    def sync(self):
        """Sync, and return its result: highlights, books, said."""
        return self.done(self.s.sync(self.device))[0]

    def client(self):
        """A signed-in test client. Its get, post and so on return the JSON and check that the answer was good."""
        from quire.server import create_app
        app = create_app(self.s, "secret")
        c = app.test_client()
        c.get("/?t=secret", base_url="http://127.0.0.1")

        class Client:
            def call(self, method, path, expect=200, **more):
                r = c.open(path, method=method, base_url="http://127.0.0.1", headers={"X-Quire": "1"}, **more)
                assert r.status_code == expect, (r.status_code, r.get_json(silent=True))
                return r.get_json(silent=True) if r.is_json else r

            def __getattr__(self, method):
                return lambda path, **more: self.call(method.upper(), path, **more)
        return Client()

    def close(self):
        self.s.close()
