"""The symbol on a folder goes by its name. One without a name yet, as in a new category, gets the book."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "quire" / "static"


def test_a_folder_without_a_name_has_a_symbol():
    """The regular expressions need at least a letter, so there must be something to fall back on. Without it, New category doesn't open."""
    code = (STATIC / "symbols.js").read_text(encoding="utf-8")
    fallback = re.search(r"export const symbolFor = .*\|\| '(\w+)';", code)
    assert fallback and re.search(rf"^  {fallback[1]}: \[", code, re.M)
