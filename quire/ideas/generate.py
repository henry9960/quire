"""Generate: stories of your own. Only listed in Settings for now."""
from __future__ import annotations

from . import Idea


class Generate(Idea):
    key = "generate"
    label = "Generate"
    what = "Write your own stories with Quire."
    ready = False
