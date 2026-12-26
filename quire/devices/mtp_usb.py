"""Newer Kindles on a Mac, which has no MTP of its own: Quire sends the USB packets itself.

It keeps to the requests that 2024 Kindles are known to answer well, and never resets one: they leave USB when that
happens and stay away until the cable is pulled out and put back. `usb.py` finds the Kindle and carries the packets.
"""
from __future__ import annotations

import io
import struct
import time

from ..util import QuireError
from .base import NotReady, Progress
from .portable import Entry, PortableKindle, explain

# What each packet is, and the requests used here.
REQUEST, DATA, ANSWER = 1, 2, 3
DEVICE_INFO, OPEN, CLOSE, STORES, STORE_INFO = 0x1001, 0x1002, 0x1003, 0x1004, 0x1005
CHILDREN, OBJECT_INFO, WHOLE, DELETE, SEND_INFO, SEND, PART = 0x1007, 0x1008, 0x1009, 0x100B, 0x100C, 0x100D, 0x101B
PROPERTY = 0x9803
SIZE_PROPERTY = 0xDC04
FOLDER, UNDEFINED = 0x3001, 0x3000
OK, NO_SUCH_OBJECT, PROTECTED, BUSY, PARTLY, ALREADY_OPEN = 0x2001, 0x2009, 0x200D, 0x2019, 0x2012, 0x201E
KINDS = {NO_SUCH_OBJECT: "stale", 0x201A: "stale", 0x2008: "stale", BUSY: "busy", 0x200F: "busy", 0x200E: "busy", 0x200C: "full",
         0x2013: "locked", 0x2003: "gone", 0x2004: "gone", 0x2005: "unsupported", 0x2006: "unsupported"}
LOST = {"gone", "slow", "stall"}  # the two sides no longer agree on what comes next, so the connection is done for
ALL = 0xFFFFFFFF
CHUNK = 128 * 1024  # a multiple of every packet size
PIECE = 512 * 1024  # how much of a file is asked for at a time
# Seconds to wait for each step, so that a Kindle that has stopped answering can't hold up the others.
OPENING, WRITING, READING, THINKING, STORING = 5, 10, 15, 30, 60


class MtpError(Exception):
    def __init__(self, kind: str, code: int = 0, who: str = ""):
        super().__init__(f"{kind} {code:#06x} {who}".strip())
        self.kind, self.code, self.who = kind, code, who


def friendly(e: MtpError, name: str) -> QuireError:
    if e.kind == "held":
        if not e.who:
            return QuireError(f"Another program is using {name}. Close programs that could be, such as Image Capture, calibre or "
                              "OpenMTP, then unplug it and plug it back in.")
        return QuireError(f"{e.who} is using {name}. Quit it, then unplug {name} and plug it back in.")
    if e.kind == "locked":
        return NotReady(f"{name} isn't showing its storage. Unlock the Kindle, then try again.")
    return explain("gone" if e.kind in LOST else e.kind, name, f"0x{e.code:04X}")


# -- the packets ------------------------------------------------------------------------
class Reader:
    """Takes values off the front of an answer, one after another."""

    def __init__(self, data: bytes):
        self.data, self.at = data, 0

    def take(self, form: str) -> int:
        try:
            (value,) = struct.unpack_from("<" + form, self.data, self.at)
        except struct.error:
            raise MtpError("other") from None
        self.at += struct.calcsize("<" + form)
        return value

    def many(self, form: str) -> list[int]:
        count = self.take("I")
        if count * struct.calcsize(form) > len(self.data) - self.at:
            raise MtpError("other")
        return [self.take(form) for _ in range(count)]

    def text(self) -> str:
        size = self.take("B") * 2
        raw = self.data[self.at:self.at + size]
        self.at += size
        return raw.decode("utf-16-le", "replace").split("\0")[0]


def text(s: str) -> bytes:
    raw = s.encode("utf-16-le", "replace")
    if len(raw) > 508:
        raise QuireError("That name is too long for the Kindle.")
    return bytes([len(raw) // 2 + 1]) + raw + b"\0\0" if s else b"\0"


class Session:
    """One conversation with one Kindle: a request, perhaps some data, then an answer.

    `pipe` has write(data, seconds), read(size, seconds), clear(), cancel(number), busy() and close(), and raises MtpError.
    """

    def __init__(self, pipe):
        self.pipe, self.dead, self.number, self.spare = pipe, False, 0, b""
        try:
            self._open()
        except MtpError as e:
            if e.kind not in LOST:
                raise
            self._drain()  # perhaps the end of something that the last connection never read
            self.dead = False
            self._open()
        r = Reader(self.ask(DEVICE_INFO, wait=OPENING))
        for form in "HIH":
            r.take(form)
        r.text()
        r.take("H")
        self.can = set(r.many("H"))
        for _ in range(4):
            r.many("H")
        r.text()
        self.model = r.text()

    def _open(self) -> None:
        self.number = 0
        try:
            self.call(OPEN, 1, wait=OPENING)
        except MtpError as e:
            if e.code != ALREADY_OPEN:
                raise
            self.call(CLOSE, wait=OPENING)  # left over from a program that stopped suddenly
            self.number = 0
            self.call(OPEN, 1, wait=OPENING)

    def close(self) -> None:
        try:
            if not self.dead:
                self.call(CLOSE, wait=OPENING)
        except MtpError:
            pass
        self.dead = True
        self.pipe.close()

    def ask(self, code: int, *params: int, wait: float = THINKING) -> bytes:
        """The data that comes back for a request."""
        out = bytearray()
        self.call(code, *params, sink=out.extend, wait=wait)
        return bytes(out)

    def call(self, code: int, *params: int, send=None, sink=None, wait: float = THINKING) -> list[int]:
        """Returns the numbers in the answer. `send` is (file, size, progress) and `sink` is given any data that arrives."""
        if self.dead:
            raise MtpError("gone")
        number, self.number = self.number, self.number + 1
        try:
            request = struct.pack(f"<IHHI{len(params)}I", 12 + 4 * len(params), REQUEST, code, number, *params)
            try:
                self._write(request)
            except MtpError as e:
                if e.kind != "stall":
                    raise
                self.pipe.clear()  # it didn't take the request, so asking again is safe
                self._write(request)
            if send:
                self._send(code, number, *send)
            return self._answer(code, number, sink, wait)
        except MtpError as e:
            self.dead = self.dead or e.kind in LOST
            raise
        except BaseException:  # the person stopped it, or a file on this computer failed
            self._cancel(number)
            raise

    def _write(self, data) -> None:
        left = memoryview(data)
        while left:
            sent = self.pipe.write(left, WRITING)
            if not sent:
                raise MtpError("gone")
            left = left[sent:]

    def _send(self, code: int, number: int, f, size: int, progress: Progress) -> None:
        part, left = struct.pack("<IHHI", 12 + size, DATA, code, number), size
        try:
            while True:
                fresh = f.read(min(left, CHUNK - len(part)))
                left -= len(fresh)
                part += fresh
                if left and len(part) < CHUNK:
                    if not fresh:
                        raise QuireError("The book changed while it was being copied. Try again.")
                    continue
                self._write(part)
                if size:
                    progress((size - left) / size)
                if not left:
                    break
                part = b""
            if len(part) % self.pipe.packet == 0:
                self.pipe.write(b"", WRITING)  # an empty packet says that was the end
        except MtpError as e:
            if e.kind != "stall":  # it stopped listening because it is about to say what is wrong
                raise
            self.pipe.clear()

    def _packet(self, wait: float) -> bytes:
        """The next bytes there are. A few empty packets may come first: they end a transfer that filled its last one."""
        if self.spare:
            data, self.spare = self.spare, b""
            return data
        for _ in range(4):
            try:
                data = self.pipe.read(self.pipe.packet, wait)
            except MtpError as e:
                if e.kind != "stall":
                    raise
                self.pipe.clear()
                continue
            if data:
                return data
        raise MtpError("gone")

    def _answer(self, code: int, number: int, sink, wait: float) -> list[int]:
        for _ in range(16):
            head = self._packet(wait)
            while len(head) < 12:
                head += self._packet(READING)
            length, kind, got, whose = struct.unpack_from("<IHHI", head)
            self.spare = head[12:]
            mine = whose == number  # anything else is what a stopped request had left to say
            if length < 12 or length == ALL or kind not in (DATA, ANSWER):
                raise MtpError("gone")
            if kind == DATA:
                self._body(length - 12, sink if mine and got == code else None)
                continue
            params = bytearray()
            self._body(length - 12, params.extend)
            if mine:
                if got != OK:
                    raise MtpError(KINDS.get(got, "other"), got)
                return list(struct.unpack(f"<{len(params) // 4}I", params[:len(params) // 4 * 4]))
        raise MtpError("gone")

    def _body(self, left: int, sink) -> None:
        packet = self.pipe.packet
        while left:
            data = self.spare or self.pipe.read(min(CHUNK, -(-left // packet) * packet), READING)
            if not data:
                raise MtpError("gone")
            part, self.spare = data[:left], data[left:]
            left -= len(part)
            if sink:
                sink(part)

    def _cancel(self, number: int) -> None:
        """Stop a request half-way and leave the connection fit for the next one."""
        try:
            self.pipe.cancel(number)
            end = time.monotonic() + OPENING
            while self.pipe.busy():
                if time.monotonic() > end:
                    raise MtpError("slow")
                time.sleep(0.05)
            self._drain()
        except MtpError:
            self.dead = True

    def _drain(self) -> None:
        """Throw away whatever was already on its way."""
        self.spare = b""
        for _ in range(256):
            try:
                self.pipe.read(CHUNK, 0.2)
            except MtpError as e:
                if e.kind == "slow":
                    return
                if e.kind != "stall":
                    raise
                self.pipe.clear()
        raise MtpError("slow")


class Enough(Exception):
    pass


# -- the Kindle ---------------------------------------------------------------------------
class UsbKindle(PortableKindle):
    """Ids are "s" and a storage's number, or just an object's number."""
    Failure = MtpError

    def __init__(self, key: str, name: str, session: Session, identity: str = ""):
        super().__init__(key, name, identity)
        self.session = session
        self.store = ALL

    def close(self):
        self.session.close()

    def _explain(self, e):
        return friendly(e, self.name)

    def _still_there(self):
        self.session.ask(STORES)

    @staticmethod
    def _handle(object_id: str) -> int:
        return ALL if object_id[:1] == "s" else int(object_id)

    def _ids(self, parent):
        store = int(parent[1:]) if parent[:1] == "s" else self.store
        return [str(n) for n in Reader(self.session.ask(CHILDREN, store, 0, self._handle(parent))).many("I")]

    def _ask(self, object_id, parent):
        for attempt in range(4):  # a busy device gets a moment
            try:
                return self._describe(object_id, parent)
            except MtpError as e:
                if e.kind == "stale":
                    return None
                if e.kind != "busy" or attempt == 3:
                    raise
                time.sleep(0.25)
        raise AssertionError

    def _describe(self, object_id: str, parent: str) -> Entry:
        info = Reader(self.session.ask(OBJECT_INFO, int(object_id)))
        info.take("I")
        folder = info.take("H") == FOLDER
        info.take("H")
        size: int | None = info.take("I")
        info.at = 52
        name = info.text()
        if size == ALL and not folder:  # too large for this answer
            try:
                size = Reader(self.session.ask(PROPERTY, int(object_id), SIZE_PROPERTY)).take("Q")
            except MtpError as e:
                if e.kind in LOST:
                    raise
                size = None
        return Entry(object_id, name, folder, size, parent)

    def _stores(self):
        out = []
        try:
            for n in Reader(self.session.ask(STORES)).many("I"):
                if not n & 0xFFFF:  # a slot with nothing in it
                    continue
                r = Reader(self.session.ask(STORE_INFO, n))
                r.at = 6
                total, free = r.take("Q"), r.take("Q")
                out.append((f"s{n}", free if free <= total else None, total))
        except MtpError as e:
            if e.kind != "locked":
                raise
        if out:
            self.store = int(max(out, key=lambda s: s[2])[0][1:])
        return out

    def _announce(self, parent: str, name: str, form: int, size: int) -> int:
        """Say what is coming, and get the number it will have."""
        above = self._handle(parent)
        data = struct.pack("<IHHIHIIIIIIIHII", self.store, form, 0, size, 0, 0, 0, 0, 0, 0, 0,
                           0 if above == ALL else above, form == FOLDER, 0, 0) + text(name) + bytes(3)
        answer = self.session.call(SEND_INFO, self.store, above, send=(io.BytesIO(data), len(data), lambda _: None))
        if len(answer) < 3:
            raise MtpError("other")
        return answer[2]

    def _new_folder(self, parent, name):
        return str(self._announce(parent, name, FOLDER, 0))

    def _upload(self, parent, name, f, size, progress):
        if size >= ALL - 12:
            raise QuireError("Books over 4 GB can't be copied to a Kindle.")
        made = self._announce(parent, name, UNDEFINED, size)
        try:
            self.session.call(SEND, send=(f, size, progress), wait=STORING)
        except BaseException:
            try:
                self.session.call(DELETE, made, 0, wait=OPENING)
            except MtpError:  # it had thrown the unfinished copy away itself, or it has gone
                pass
            raise

    def _read(self, object_id, size, sink, progress, only=None):
        want, done = size if only is None else only, 0

        def keep(part):
            nonlocal done
            sink.write(part)
            done += len(part)

        def tell():
            progress(min(1.0, done / max(1, size or done)))

        def until_enough(part):
            keep(part)
            tell()
            if only is not None and done >= only:
                raise Enough
        in_pieces = want is not None and want < ALL and PART in self.session.can
        while in_pieces and done < want:
            before, piece = done, min(PIECE, want - done)
            try:
                self.session.call(PART, int(object_id), done, piece, sink=keep)
            except MtpError as e:
                if e.kind != "unsupported" or done:
                    raise
                self.session.can.discard(PART)
                in_pieces = False
                break
            tell()
            if done - before < piece:
                break
        if not in_pieces:
            try:
                self.session.call(WHOLE, int(object_id), sink=until_enough)
            except Enough:
                return
        if size is not None and done != size:
            raise QuireError(f"The copy from {self.name} was incomplete. Try again.")

    def _remove(self, object_id):
        try:
            self.session.call(DELETE, int(object_id), 0)
        except MtpError as e:
            if e.code not in (NO_SUCH_OBJECT, PROTECTED, PARTLY):
                raise
            raise QuireError(f"{self.name} didn't delete that file.") from e
