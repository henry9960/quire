"""Writes OPTIONS.md from the descriptions in quire/ideas. Run it after changing one: python docs/make_options.py"""
import importlib
import pkgutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from quire import ideas  # noqa: E402

HEAD = """# Design options

Every switch in *Design options*, at the bottom of Quire's sidebar. **On** and **off** say how each one starts; a change
is kept with your library.

This page is made from the code by `python docs/make_options.py`. Change the descriptions in `quire/ideas`, not here.
"""


def text() -> str:
    found = []
    for m in sorted(pkgutil.iter_modules(ideas.__path__), key=lambda m: m.name):
        module = importlib.import_module(f"quire.ideas.{m.name}")
        found += [c for c in vars(module).values()
                  if isinstance(c, type) and issubclass(c, ideas.Idea) and c.key and c.__module__ == module.__name__]
    out = [HEAD]
    for group in ideas.GROUPS:
        if group == ideas.GROUPS[-1]:
            out.append(f"\n## {group}\n\nThese are listed in the panel, but can't be turned on.\n\n| | |\n|---|---|\n")
            out += [f"| **{i.label}** | {i.what} |\n" for i in found if i.switch and i.group == group]
            continue
        out.append(f"\n## {group}\n\n| | Starts | On | Off |\n|---|---|---|---|\n")
        for i in (i for i in found if i.switch and i.group == group):
            off = i.off.removeprefix("Off: ")
            notes = f" *{i.unproven}*" if i.unproven else ""
            out.append(f"| **{i.label}** | {'on' if i.default else 'off'} | {i.what}{notes} | {off[0].upper()}{off[1:]} |\n")
    out.append("\n## Built in\n\nThese have no switch. They are part of Quire.\n\n| | |\n|---|---|\n")
    out += [f"| **{i.label}** | {i.what} |\n" for i in found if not i.switch]
    return "".join(out)


if __name__ == "__main__":
    Path(__file__).with_name("OPTIONS.md").write_text(text(), encoding="utf-8", newline="\n")
