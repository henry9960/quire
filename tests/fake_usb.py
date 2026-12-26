"""A pretend newer Kindle at the far end of a USB cable. It understands MTP's packets and is strict about them."""
import struct
from collections import deque

from fake_kindle import STORAGE

from quire.devices.mtp_usb import MtpError

ALL = 0xFFFFFFFF
PARAMS = {0x1002: 1, 0x1007: 3, 0x1008: 1, 0x1009: 1, 0x100B: 2, 0x100C: 2, 0x101B: 3, 0x1005: 1, 0x9803: 2}
OPERATIONS = [0x1001, 0x1002, 0x1003, 0x1004, 0x1005, 0x1007, 0x1008, 0x1009, 0x100B, 0x100C, 0x100D, 0x101B, 0x9803]


def text(s):
    return bytes([len(s.encode("utf-16-le")) // 2 + 1]) + s.encode("utf-16-le") + b"\0\0" if s else b"\0"


class FakePipe:
    """What the cable carries. A test can turn on each thing that a real one gets up to."""

    def __init__(self, disk, packet=512):
        self.disk, self.packet = disk, packet
        self.waiting = deque()    # transfers on their way to the computer, each as the bytes before its short packet
        self.coming, self.expects = bytearray(), None
        self.session = self.already_open = False
        self.last = -1
        self.unplugged = self.silent = False
        self.operations = list(OPERATIONS)
        self.header_alone = False  # sends each header in a packet of its own
        self.no_empty = False      # leaves out the empty packet after a full one
        self.dribble = None        # hands over at most this many bytes at a time
        self.stall_next = None     # "in" or "out"
        self.stalled = set()
        self.deaf_to_cancel = False
        self.busy_for = 0
        self.refuse = {}           # {operation: answer}
        self.sizes = {}            # {node id: a size without the bytes to go with it}
        self.log, self.cleared, self.closed, self.cancelled = [], 0, False, 0
        self.receiving = None

    # -- the computer's end -------------------------------------------------------------
    def _alive(self, end=None):
        if self.unplugged:
            raise MtpError("gone")
        if end and self.stall_next == end:
            self.stall_next = None
            self.stalled.add(end)
        if end in self.stalled:
            raise MtpError("stall")

    def write(self, data, seconds):
        assert 0 < seconds <= 60
        self._alive("out")
        if self.silent:
            raise MtpError("slow")
        data = bytes(data)
        if self.disk.fail_after is not None and self.receiving and len(self.coming) >= self.disk.fail_after:
            self.unplugged = True
            raise MtpError("gone")
        self.coming += data
        if self.receiving:
            self.disk.streams = 1
        if len(data) % self.packet or not data:  # a short packet, so that was the whole of it
            whole, self.coming = bytes(self.coming), bytearray()
            self._arrived(whole)
        return len(data)

    def read(self, size, seconds):
        assert 0 < seconds <= 60 and size and size % self.packet == 0, "a real Kindle would overflow the buffer"
        self._alive("in")
        if self.silent or not self.waiting:
            raise MtpError("slow")
        size = min(size, self.dribble or size)
        now = self.waiting[0]
        part, rest = now[:size], now[size:]
        if len(part) == size and (rest or not self.no_empty):
            self.waiting[0] = rest  # an empty packet is still to come
        else:
            self.waiting.popleft()
        if not self.waiting:
            self.disk.streams = 0
        return part

    def clear(self):
        self._alive()
        self.stalled.clear()
        self.cleared += 1

    def cancel(self, number):
        self._alive()
        assert number == self.last
        self.cancelled += 1
        if self.deaf_to_cancel:
            self.busy_for = 10 ** 9
            return
        self.waiting.clear()
        self.coming, self.expects, self.receiving = bytearray(), None, None
        self.disk.streams, self.busy_for = 0, 2

    def busy(self):
        self._alive()
        self.busy_for -= 1
        return self.busy_for > 0

    def close(self):
        self.closed = self.disk.closed = True

    # -- the Kindle's end -----------------------------------------------------------------
    def _say(self, kind, code, number, body=b""):
        head = struct.pack("<IHHI", 12 + len(body), kind, code, number)
        self.waiting.extend([head, body] if self.header_alone and body else [head + body])

    def _arrived(self, whole):
        length, kind, code, number = struct.unpack_from("<IHHI", whole)
        assert length == len(whole), "the length has to match what was sent"
        if kind == 1:
            assert self.expects is None, "it was waiting for data"
            assert number == (0 if code == 0x1002 else self.last + 1)
            self.last = number
            params = struct.unpack(f"<{(length - 12) // 4}I", whole[12:])
            assert len(params) == PARAMS.get(code, 0)
            self.log.append(code)
            if code in (0x100C, 0x100D) and code not in self.refuse:
                self.expects = code, params
                if code == 0x100D:
                    self.receiving = True
                return
            answer = self._do(code, number, params, b"")
        else:
            assert kind == 2 and self.expects and self.expects[0] == code and number == self.last
            (code, params), self.expects, self.receiving, self.disk.streams = self.expects, None, None, 0
            answer = self._do(code, number, params, whole[12:])
        if answer is not None:
            code, *values = answer if isinstance(answer, tuple) else (answer,)
            self._say(3, code, number, struct.pack(f"<{len(values)}I", *values))

    def _node(self, handle):
        return self.disk.nodes.get(f"o{handle}")

    def _do(self, code, number, params, data):
        disk = self.disk
        reply = lambda body: self._say(2, code, number, body)  # noqa: E731
        if code in self.refuse:
            return self.refuse[code]
        if code == 0x1002:
            if self.already_open:
                self.already_open = False
                self.last = 0
                self.session = True
                return 0x201E
            self.session = True
            return 0x2001
        assert self.session, "no session is open"
        if code == 0x1003:
            self.session = False
            return 0x2001
        if code == 0x1001:
            model = "" if disk.model_fails else disk.model
            disk.model_fails = max(0, disk.model_fails - 1)
            reply(struct.pack("<HIH", 100, 6, 100) + text("microsoft.com/WMDRMPD:10.1; ") + b"\0\0"
                  + struct.pack(f"<I{len(self.operations)}H", len(self.operations), *self.operations)
                  + struct.pack("<I2H", 2, 0x4002, 0x4003) + bytes(4) * 2 + struct.pack("<IH", 1, 0x3000)
                  + text("Amazon") + text(model) + text("") + text(""))
            return 0x2001
        if code == 0x1004:
            stores = [] if disk.locked else [0x10001]
            reply(struct.pack(f"<I{len(stores)}I", len(stores), *stores))
            return 0x2001
        if disk.locked:
            return 0x2013
        if code == 0x1005:
            assert params == (0x10001,)
            reply(struct.pack("<HHHQQI", 3, 2, 0, 16 * 10 ** 9, 2 ** 64 - 1 if disk.no_free else disk.free, ALL)
                  + text("Internal Storage") + text(""))
            return 0x2001
        if code == 0x1007:
            parent = disk.storage if params[2] == ALL else f"o{params[2]}"
            if parent not in disk.nodes:
                return 0x2009
            found = [int(n.id[1:]) for n in disk.children(parent)]
            reply(struct.pack(f"<I{len(found)}I", len(found), *found))
            return 0x2001
        if code == 0x100C:
            return self._announced(params, data)
        if code == 0x100D:
            return self._received(data)
        node = self._node(params[0])
        if node is None or node.category == STORAGE:
            return 0x2009
        if code == 0x1008:
            disk.gets += 1
            if disk.gone_after is not None and disk.gets > disk.gone_after:
                self.unplugged = True
                return 0x2002
            size = self.sizes.get(node.id, 0 if node.folder else disk.reported_size(node))
            parent = 0 if node.parent == disk.storage else int(node.parent[1:])
            # A nameless folder is followed by its date, as on the 2024 models.
            reply(struct.pack("<IHHIHIIIIIIIHII", 0x10001, 0x3001 if node.folder else 0x3000, 0,
                              ALL if disk.no_size else min(size, ALL), 0, 0, 0, 0, 0, 0, 0, parent, node.folder, 0, 0)
                  + text(node.name) + text("20260101T000000") + text("20260101T000000") + b"\0")
            return 0x2001
        if code == 0x9803:
            assert params[1] == 0xDC04
            if disk.no_size:
                return 0x2002
            reply(struct.pack("<Q", self.sizes.get(node.id, len(node.data))))
            return 0x2001
        if code == 0x100B:
            if disk.children(node.id):
                return 0x2012
            del disk.nodes[node.id]
            return 0x2001
        assert code in (0x1009, 0x101B)
        disk.streams = 1
        if code == 0x1009:
            reply(node.data)
            return 0x2001
        part = node.data[params[1]:params[1] + params[2]]
        reply(part)
        return 0x2001, len(part)

    def _announced(self, params, data):
        store, form, _, size, *_, parent, kind, _, _ = struct.unpack_from("<IHHIHIIIIIIIHII", data)
        count = data[52]
        name = data[53:53 + 2 * count].decode("utf-16-le")
        # 2024 models turn down anything that isn't laid out to the byte.
        if len(data) != 53 + 2 * count + 3 or name[-1:] != "\0" or store != 0x10001 or params[1] != (parent or ALL):
            return 0xA806
        above = self.disk.storage if params[1] == ALL else f"o{params[1]}"
        if above not in self.disk.nodes:
            return 0x201A
        if form == 0x3001:
            assert kind == 1 and size == 0
            return 0x2001, store, params[1], int(self.disk.add(name[:-1], above, folder=True).id[1:])
        assert form == 0x3000
        self.disk.n += 1
        self.promised = f"o{self.disk.n}", name[:-1], above, size
        return 0x2001, store, params[1], self.disk.n

    def _received(self, data):
        from fake_kindle import Node
        ident, name, above, size = self.promised
        assert len(data) == size
        self.disk.nodes[ident] = Node(ident, name, above, data=data[:-5] if self.disk.truncate else data)
        return 0x2001
