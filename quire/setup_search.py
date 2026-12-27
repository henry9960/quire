"""Set up the Z-Library search on this computer: python -m quire.setup_search. Quire runs it by itself when it is first needed.

Works on Windows and on a Mac, with the standard library only. Everything goes inside this app's folder, in node_modules, except
Node.js and uv: when the computer doesn't have them, Quire fetches its own copies into .quire in the user's folder.
It can be run again at any time, also after it was interrupted: what is already there is kept."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from .tools import MAC_CERTIFICATES, fetch_program, find_program, own_program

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


BUSY = 2  # what this ends with when it is already running
MARK = "@quire"  # begins the lines meant for Quire's window
LOCK = Path.home() / ".quire" / "search.lock"
_window = False


class Stop(Exception):
    """Setup can't go on, with what to do about it."""


def say(what: str, share: float) -> None:
    """The step that begins, and how much of the whole comes before it."""
    short = re.sub(r"^\d of \d: ", "", what)
    print(f"{MARK} {share} {short[0].upper()}{short[1:]}" if _window else f"\n{what}", flush=True)


@contextmanager
def alone():
    """Two at once would undo each other's work. The computer lets go of the file however this ends."""
    LOCK.parent.mkdir(exist_ok=True)
    with open(LOCK, "a+b") as f:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def version(program: str) -> tuple[int, ...]:
    try:
        said = subprocess.run([program, "--version"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60).stdout
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return ()
    found = re.search(r"\d+(\.\d+)+", said)
    return tuple(map(int, found[0].split("."))) if found else ()


def need(name: str, title: str, least: tuple[int, ...], where: str, share: float) -> str:
    """The program, once it is known to be new enough. One that is missing or too old is fetched."""
    wanted, program = ".".join(map(str, least)), find_program(name)
    has = version(program) if program else ()
    if has < least:
        say(f"Fetching {title}", share)
        try:
            own = fetch_program(name)
        except OSError as e:
            raise Stop(f"{title} couldn't be fetched ({e}). Check your internet connection. {AGAIN}") from e
        if own and version(own) >= least:
            return own
    if not program:
        raise Stop(f"{title} {wanted} or newer is needed, and wasn't found. {where}")
    if has < least:
        what = f"is version {'.'.join(map(str, has))}" if has else "doesn't start"
        raise Stop(f"{title} {wanted} or newer is needed. The one at {program} {what}. {where}")
    return program


def find_node() -> str:
    return need("node", "Node.js", NODE, "Get the LTS version from https://nodejs.org.", 0.01)


def find_uv() -> str:
    mac = ", or with Homebrew: brew install uv" if sys.platform == "darwin" else ""
    return need("uv", "uv", UV, f"See https://docs.astral.sh/uv/getting-started/installation/{mac}.", 0.1)


def surroundings(node: str) -> dict[str, str]:
    """npm asks for plain "node", so that has to be the one that was found."""
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT")}
    env["PATH"] = os.pathsep.join([str(Path(node).parent), env.get("PATH", "")])
    env["NLTK_DATA"] = str(SERVER / ".nltk_data")
    if own_program("uv"):  # then a Python it has to fetch goes beside it, where Start Quire may have put one already
        env.update(UV_PYTHON_INSTALL_DIR=str(Path.home() / ".quire" / "python"), UV_PYTHON_INSTALL_BIN="0", UV_PYTHON_INSTALL_REGISTRY="0")
    return env


def run(what: str, command: list[str], folder: Path, env: dict[str, str], share: float = 0) -> None:
    say(what, share)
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


def installed() -> bool:
    """Whether setup got to its last step, judged by the files alone. main() really tries it."""
    words = SERVER / ".nltk_data" / "tokenizers"
    return bool(find_program("node")) and fetched() and PYTHON.is_file() and all((words / w).is_dir() for w in WORDS)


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
    """Start the server as Discover does and ask for its tools. This needs no login."""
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
        run("1 of 3: the search program", [npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"], HERE, env, 0.15)
    skip = ["zlibrary", *(NOT_ON_A_MAC if sys.platform == "darwin" else ())]
    run("2 of 3: its Python packages. This can take a few minutes.", [uv, "sync", "--frozen", "--no-dev", "--python", PYTHONS,
        *(x for name in skip for x in ("--no-install-package", name))], SERVER, env, 0.35)
    if sys.platform == "darwin" and MAC_CERTIFICATES.is_file():
        env = {"SSL_CERT_FILE": str(MAC_CERTIFICATES), **env}
    # nltk's own command asks what to do when a download fails, or says that all went well.
    fetch = "import nltk, sys; sys.exit(not all([nltk.download(x, download_dir=sys.argv[1]) for x in sys.argv[2:]]))"
    run("3 of 3: its word lists", [str(PYTHON), "-c", fetch, env["NLTK_DATA"], *WORDS], SERVER, env, 0.88)


def main() -> int:
    with alone() as free:
        if free:
            return _main()
    print("The Z-Library search is already being set up. Wait for that to finish.", file=sys.stderr)
    return BUSY


def _main() -> int:
    try:
        node = find_node()
        env = surroundings(node)
        names = ready(node, env)
        if not names:
            uv = find_uv()
            env = surroundings(node)
            print("Setting up the Z-Library search. This happens once on each computer and needs the internet.", flush=True)
            install(node, uv, env)
            say("Checking that it works", 0.93)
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
    print(f"\nThe Z-Library search is set up: its search program answered with {len(names)} tools.")
    print("Open Discover in Quire. It asks for your Z-Library login if it doesn't have it yet.")
    return 0


if __name__ == "__main__":
    _window = "--window" in sys.argv
    sys.exit(main())
