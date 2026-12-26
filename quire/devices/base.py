"""What every device can do, however it is connected."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..util import QuireError

Progress = Callable[[float], None]

# Formats each kind of reader opens when copied over USB, best first.
PROFILES = {
    "kindle": ("azw3", "azw", "mobi", "prc", "kfx", "pdf", "txt"),
    "kobo": ("epub", "pdf", "cbz", "mobi", "txt", "html"),
    "folder": ("epub", "azw3", "mobi", "azw", "prc", "pdf", "cbz", "fb2", "docx", "txt", "html", "kfx"),
}
LISTED = {"azw3", "azw", "mobi", "prc", "kfx", "pdf", "txt", "epub", "cbz", "fb2", "docx"}
TAG = re.compile(r"\s*\[q([0-9a-f]{8})\]")
CLIPPINGS = "My Clippings.txt"
SUBFOLDER = "Quire"
SIDECAR_LIMIT = 5_000_000
SIDECAR_DEPTH = 5


@dataclass
class DeviceFile:
    id: str            # opaque handle: a path or an MTP object id
    name: str
    path: str          # where it is, for display
    size: int
    modified: str = ""
    book: int | None = None  # the matching library book, filled in by the service
    format: str = field(init=False)

    def __post_init__(self):
        self.format = Path(self.name).suffix.lower().lstrip(".")

    @property
    def tag(self) -> str | None:
        m = TAG.search(self.name)
        return m.group(1) if m else None

    @property
    def title(self) -> str:
        stem = TAG.sub("", Path(self.name).stem)
        return re.sub(r"_B[0-9A-Z]{9}$|_[0-9A-F]{32}$|-asin_.*$", "", stem).replace("_", " ").strip() or self.name


class NotReady(QuireError):
    """The device is there but locked. It comes back by itself, so the connection is kept."""


class Device:
    id = ""
    name = ""
    profile = "folder"
    connection = "folder"  # "usb", "mtp" or "folder"
    can_eject = False

    def space(self) -> tuple[int | None, int]:
        """(free, total) bytes. Free is None when the device doesn't say."""
        raise NotImplementedError

    def list_books(self) -> list[DeviceFile]:
        raise NotImplementedError

    def send(self, source: Path, name: str, progress: Progress) -> None:
        raise NotImplementedError

    # `name` is what the person saw in the list. A device that renumbers its files must not act on another one.
    def fetch(self, file_id: str, dest: Path, progress: Progress, name: str | None = None) -> None:
        raise NotImplementedError

    def delete(self, file_id: str, name: str | None = None) -> None:
        raise NotImplementedError

    def clippings(self) -> bytes | None:
        return None

    def reading(self, file: DeviceFile) -> tuple[list[bytes], bytes]:
        """(the files that say how far this book has been read, the start of the book). Both empty if it was never opened."""
        return [], b""

    def sidecars(self, file: DeviceFile) -> dict[str, bytes]:
        """Everything the Kindle keeps in the .sdr folder beside a book, by name; "folder/name" for what is deeper.
        Files over SIDECAR_LIMIT are left out. Empty if the book was never opened."""
        return {}

    def put_sidecars(self, file: DeviceFile, files: dict[str, bytes]) -> None:
        """Write such files back beside the book, over those with the same names. Others stay."""
        raise QuireError(f"{self.name} doesn't keep reading records beside its books.")

    def screenshots(self) -> list[tuple[str, str, int | None, str]]:
        """[(id, name, size, modified)] of the pictures a Kindle took of its own pages. Size is None and modified "" when it doesn't say."""
        return []

    def fetch_screenshot(self, file_id: str, dest: Path) -> None:
        """Copy one that screenshots() listed."""
        raise QuireError(f"{self.name} has no screenshots.")

    def thumbnail(self, name: str, data: bytes) -> bool:
        """Store a cover for the Kindle's library view. Best effort."""
        return False

    def eject(self) -> None:
        pass

    def describe(self) -> dict:
        free, total = self.space()
        return {"id": self.id, "name": self.name, "profile": self.profile, "connection": self.connection,
                "free": free, "total": total, "can_eject": self.can_eject}


def is_screenshot(name: str, folder: bool) -> bool:
    """Newer Kindles keep them in a folder of their own, older ones among the files at the top."""
    return bool(re.search(r"\.(png|jpe?g|gif|bmp)$", name, re.I)) and name[:1] != "." and (folder or name.lower().startswith("screenshot"))


def sidecar_names(files: dict[str, bytes]) -> dict[str, list[str]]:
    """{name: its parts}, refusing anything that could land outside the book's own .sdr folder."""
    out = {}
    for name, data in files.items():
        parts = name.split("/")
        if len(parts) > SIDECAR_DEPTH or any(not p.strip(". ") or p != p.rstrip(". ") or re.search(r'[\\:*?"<>|\x00-\x1f]', p) for p in parts):
            raise QuireError("Those reading records have a name that isn't safe to write.")
        if len(data) > SIDECAR_LIMIT:
            raise QuireError("Those reading records are too large.")
        out[name] = parts
    return out


def same_book(name: str, others) -> list:
    """Copies of the same Quire book among (key, name) pairs, judged by the short id in the name."""
    tag = TAG.search(name)
    return [(key, n) for key, n in others if (m := TAG.search(n)) and tag and m.group(1) == tag.group(1)]


def settle_name(name: str, copies: list) -> str:
    """Keep the name of an earlier copy, because the Kindle ties the reading position to it."""
    ext = name.rpartition(".")[2].lower()
    return next((n for _, n in copies if n.rpartition(".")[2].lower() == ext), name)
