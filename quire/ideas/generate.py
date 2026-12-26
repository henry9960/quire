"""Generate: stories of your own. Only a place in Design options for now."""
from __future__ import annotations

from . import Idea


class Generate(Idea):
    key, group = "generate", "Not ready yet"
    label = "Generate"
    what = "Write your own stories with Quire."
    switch, ready = True, False
