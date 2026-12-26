"""The storage of a pretend newer Kindle, and the two ways Quire can be connected to it.

"windows" goes through real COM objects (fake_mtp.py) and "usb" through USB packets (fake_usb.py), so the same tests
cover both. The packets work on any system.
"""
import sys

import pytest

KINDS = ["usb"] + (["windows"] if sys.platform == "win32" else [])
both_ways = pytest.mark.parametrize("way", KINDS)
STORAGE = "storage"


class Node:
    def __init__(self, id, name, parent, folder=False, data=b"", category=None):
        self.id, self.name, self.parent, self.folder, self.data, self.category = id, name, parent, folder, data, category


class Disk:
    def __init__(self, free=10 ** 9):
        self.nodes, self.n, self.free, self.fail_after = {}, 0, free, None
        self.truncate = False
        # Awkward behaviour of real devices, each off unless a test turns it on.
        self.streams = 0          # copies under way; Windows reports the device busy while one is open
        self.late = 0             # how many times a new file reports size 0 first
        self.no_size = False      # never reports sizes
        self.no_free = False      # never reports free space
        self.gone_after = None    # unplugged after this many property calls
        self.locked = False       # shows no storage
        self.model = "Kindle Paperwhite"
        self.model_fails = 0
        self.gets = 0
        self.closed = False
        self.storage = self.add("Internal Storage", "DEVICE", category=STORAGE).id
        self.documents = self.add("documents", self.storage, folder=True).id

    def add(self, name, parent, folder=False, data=b"", category=None):
        self.n += 1
        node = Node(f"o{self.n}", name, parent, folder, data, category)
        self.nodes[node.id] = node
        return node

    def children(self, parent):
        return [n for n in self.nodes.values() if n.parent == parent]

    def reported_size(self, node):
        if self.late and node.id == f"o{self.n}":
            self.late -= 1
            return 0
        return len(node.data)


def open_kindle(way, disk, key="usb#vid_1949&pid_9981#1"):
    if way == "windows":
        from fake_mtp import connect
        from quire.devices.mtp import MtpKindle
        return MtpKindle(key, "Kindle", connect(disk))
    from fake_usb import FakePipe
    from quire.devices.mtp_usb import Session, UsbKindle
    return UsbKindle(key, "Kindle", Session(FakePipe(disk)))
