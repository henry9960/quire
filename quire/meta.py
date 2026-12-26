"""The metadata record every reader and writer in Quire exchanges."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Meta:
    title: str = ""
    authors: list[str] = field(default_factory=list)
    series: str = ""
    series_index: float | None = None
    publisher: str = ""
    pubdate: str = ""
    language: str = ""
    description: str = ""
    tags: list[str] = field(default_factory=list)
    identifiers: dict[str, str] = field(default_factory=dict)
    cover: bytes | None = None
    uid: str = ""  # stable id written into Kindle files
    drm: bool = False
    problem: str = ""  # something wrong with the file that a reader would notice
    # True when the title came from the file name rather than the book itself.
    guessed: bool = False
