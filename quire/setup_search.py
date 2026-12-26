"""Set up Find books on this computer: python -m quire.setup_search

Works on Windows and on a Mac, with the standard library only. Everything goes inside this app's folder, in node_modules.
It can be run again at any time, also after it was interrupted: what is already there is kept."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .tools import MAC_CERTIFICATES, find_program

APP = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent / "integrations" / "zlibrary"
SERVER = HERE / "node_modules" / "zlibrary-mcp"
PYTHON = SERVER / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
NODE, UV = (22,), (0, 6)
PYTHONS = ">=3.10,<3.14"  # what every pinned package has a ready-made build for
WORDS = ("punkt", "punkt_tab")
# For scanned PDFs, which Quire never asks the server about. Intel Macs and older ones would have to build these themselves.
NOT_ON_A_MAC = ("cryptography", "img2pdf", "ocrmypdf", "opencv-python-headless", "pi-heif", "pikepdf")
AGAIN = "Then run this again. It carries on where it stopped."


class Stop(Exception):
    """Setup can't go on, with what to do about it."""


def version(program: str) -> tuple[int, ...]:
    try:
        said = subprocess.run([program, "--version"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60).stdout
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return ()
    found = re.search(r"\d+(\.\d+)+", said)
    return tuple(map(int, found[0].split("."))) if found else ()


def need(name: str, title: str, least: tuple[int, ...], where: str) -> str:
    """The program, once it is known to be new enough."""
    wanted, program = ".".join(map(str, least)), find_program(name)
    if not program:
        raise Stop(f"{title} {wanted} or newer is needed, and wasn't found. {where}")
    has = version(program)
    if has < least:
        what = f"is version {'.'.join(map(str, has))}" if has else "doesn't start"
        raise Stop(f"{title} {wanted} or newer is needed. The one at {program} {what}. {where}")
    return program


def find_node() -> str:
    return need("node", "Node.js", NODE, "Get the LTS version from https://nodejs.org.")


def find_uv() -> str:
    mac = ", or with Homebrew: brew install uv" if sys.platform == "darwin" else ""
    return need("uv", "uv", UV, f"See https://docs.astral.sh/uv/getting-started/installation/{mac}.")


def surroundings(node: str) -> dict[str, str]:
    """npm asks for plain "node", so that has to be the one that was found."""
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT")}
    env["PATH"] = os.pathsep.join([str(Path(node).parent), env.get("PATH", "")])
    env["NLTK_DATA"] = str(SERVER / ".nltk_data")
    return env


def run(what: str, command: list[str], folder: Path, env: dict[str, str]) -> None:
    print(f"\n{what}", flush=True)
    try:
        code = subprocess.run(command, cwd=folder, env=env, stdin=subprocess.DEVNULL).returncode
    except OSError as e:
        raise Stop(f"{Path(command[0]).name} couldn't be started ({e.strerror}). {AGAIN}") from e
    if code:
        raise Stop(f"That step didn't finish; the reason is above. Check your internet connection and close Quire. {AGAIN}")


def fetched() -> bool:
    """Whether npm got to the end. The list it leaves in node_modules is the last thing it writes."""
    def packages(file):
        return {k: v for k, v in json.loads(file.read_text(encoding="utf-8"))["packages"].items() if k}
    try:
        return packages(HERE / "node_modules" / ".package-lock.json") == packages(HERE / "package-lock.json")
    except (OSError, ValueError, KeyError):
        return False


def python_ready(env: dict[str, str]) -> bool:
    """Whether the server's Python loads all that a search does. The word lists come first: without them it would fetch its own."""
    if not PYTHON.is_file():
        return False
    test = f"import sys, nltk; [nltk.data.find('tokenizers/' + x) for x in {WORDS}]; sys.path.insert(0, 'lib'); import python_bridge"
    try:
        return subprocess.run([str(PYTHON), "-c", test], cwd=SERVER, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=300).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def tools(node: str, env: dict[str, str]) -> list[str]:
    """Start the server as Find books does and ask for its tools. This needs no login."""
    try:
        said = subprocess.run([node, str(HERE / "bridge.mjs")], input='{"operation": "inspect"}', env=env, capture_output=True,
                              text=True, encoding="utf-8", timeout=90).stdout
        names = json.loads(said)["data"]["tools"]
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return []
    return names if {"search_books", "download_book_to_file"} <= set(names) else []


def ready(node: str, env: dict[str, str]) -> list[str]:
    return tools(node, env) if fetched() and python_ready(env) else []


def install(node: str, uv: str, env: dict[str, str]) -> None:
    if not fetched():
        beside = Path(node).with_name("npm.cmd" if os.name == "nt" else "npm")
        npm = str(beside) if beside.is_file() else find_program("npm")
        if not npm:
            raise Stop(f"npm, which comes with Node.js, wasn't found. Install Node.js again from https://nodejs.org. {AGAIN}")
        run("1 of 3: the search program", [npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"], HERE, env)
    skip = ["zlibrary", *(NOT_ON_A_MAC if sys.platform == "darwin" else ())]
    run("2 of 3: its Python packages. This can take a few minutes.", [uv, "sync", "--frozen", "--no-dev", "--python", PYTHONS,
        *(x for name in skip for x in ("--no-install-package", name))], SERVER, env)
    if sys.platform == "darwin" and MAC_CERTIFICATES.is_file():
        env = {"SSL_CERT_FILE": str(MAC_CERTIFICATES), **env}
    # nltk's own command asks what to do when a download fails, or says that all went well.
    fetch = "import nltk, sys; sys.exit(not all([nltk.download(x, download_dir=sys.argv[1]) for x in sys.argv[2:]]))"
    run("3 of 3: its word lists", [str(PYTHON), "-c", fetch, env["NLTK_DATA"], *WORDS], SERVER, env)


def main() -> int:
    try:
        node = find_node()
        env = surroundings(node)
        names = ready(node, env)
        if not names:
            uv = find_uv()
            print("Setting up Find books. This happens once on each computer and needs the internet.", flush=True)
            install(node, uv, env)
            print("\nChecking that it works", flush=True)
            names = ready(node, env)
            if not names:
                raise Stop(f"Everything was installed, but the search program didn't answer. Delete the folder {HERE / 'node_modules'}, "
                           "then run this again.")
    except Stop as e:
        print(f"\n{e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped. Run this again to carry on.", file=sys.stderr)
        return 1
    print(f"\nFind books is set up: its search program answered with {len(names)} tools.")
    if not (APP / ".env").is_file():
        print(f"It still needs your Z-Library login. Copy .env.example to .env in {APP} and fill in your email and password.")
    print("If Quire is open, restart it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
