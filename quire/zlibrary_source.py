"""Optional adapter for the pinned npm zlibrary-mcp 1.4.0 stdio tools."""
from __future__ import annotations

import atexit
import json
import logging
import math
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit
from pathlib import Path

from . import mail, setup_search
from .sources import BookSource, Found, MAX_BOOK, NeedsSetup, _block, _bytes, _dotenv, _filled, _link, _texts
from .tools import find_program
from .util import BOOK_EXTS, QuireError, split_authors

BRIDGE = Path(__file__).parent / "integrations" / "zlibrary" / "bridge.mjs"
SESSION = BRIDGE.with_name("session.py")
IDLE = 30 * 60  # seconds a connection nobody uses stays open
MESSAGES = {
    "setup": "isn't set up on this computer yet. Search Z-Library in Quire, and it sets itself up.",
    "node": "needs a newer Node.js than this computer has. Open Discover in Quire and set it up again.",
    "login": "needs your login. Open Discover in Quire and add it.",
    "version": "needs zlibrary-mcp 1.4.0 with search_books. Its installed tools do not match this adapter.",
    "blocked": "was stopped by the site's browser check. This does not establish that your download quota is used up.",
    "html": "returned HTML instead of JSON. The endpoint may be a web page or browser check.",
    "rate": "is rate limiting requests (HTTP 429). Try again later.",
    "unavailable": "is temporarily unavailable (HTTP 503). Try again later.",
    "auth": "could not sign in. Check your email and password.",
    "timeout": "did not answer in time. Try again later.",
    "unreachable": "can't be reached from this computer. Your network may be blocking it. Quire tried all seven of its addresses, z-library.ec first. See whether that one opens in your browser. If not, try another network.",
    "link": "gave no download for this copy. It may be gone, or you may have used up today's downloads. Try another copy.",
    "protocol": "returned an unexpected MCP response.",
    "upstream": "could not complete the request. Its server did not provide a usable response.",
}
# The email of a login typed into Quire. Its password is in Windows Credential Manager or the Mac's Keychain.
LOGIN, VAULT = Path.home() / ".quire" / "zlibrary.json", "Quire/Z-Library"


def saved_email() -> str:
    try:
        found = json.loads(LOGIN.read_text(encoding="utf-8")).get("email")
    except (OSError, ValueError, AttributeError):
        return ""
    return found if isinstance(found, str) else ""


def save_login(email: str, password: str) -> None:
    email = email.strip()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+", email):
        raise QuireError("Enter the email address of your Z-Library account.")
    if not password:
        raise QuireError("Enter your Z-Library password.")
    mail.save_password(email, password, VAULT)
    LOGIN.parent.mkdir(exist_ok=True)
    new = LOGIN.with_name(LOGIN.name + ".part")
    new.write_text(json.dumps({"email": email}), encoding="utf-8")
    os.replace(new, LOGIN)
    shut_session()


def forget_login() -> None:
    LOGIN.unlink(missing_ok=True)
    mail.forget_password(VAULT)
    shut_session()


def set_up(job) -> None:
    """Run setup_search beside Quire and pass on how far it is. Stopping the job stops everything it started."""
    windows, app = os.name == "nt", setup_search.APP
    python = Path(sys.prefix) / ("Scripts/python.exe" if windows else "bin/python")
    env = {k: v for k, v in os.environ.items() if k != "__PYVENV_LAUNCHER__"} | {"PYTHONIOENCODING": "utf-8"}
    hidden = {"creationflags": subprocess.CREATE_NO_WINDOW} if windows else {}
    said: list[str] = []
    with subprocess.Popen([str(python if python.is_file() else sys.executable), "-m", "quire.setup_search", "--window"], cwd=app, env=env,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                          errors="replace", **(hidden or {"process_group": 0})) as p:
        def listen():
            for line in p.stdout:
                if line.startswith(setup_search.MARK):
                    _, share, job.current = line.strip().split(" ", 2)
                    job.fraction = float(share)
                elif line.strip():
                    said[:] = [*said[-40:], line.rstrip()]
        listener = threading.Thread(target=listen, daemon=True)
        listener.start()
        try:
            while p.poll() is None:
                job.check()
                time.sleep(0.2)
        finally:
            if windows and p.poll() is None:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, **hidden)
            elif not windows:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):  # nothing was left
                    pass
        listener.join(5)
    if p.returncode == setup_search.BUSY:
        raise QuireError("The Z-Library search is already being set up by another Quire. Try again in a few minutes.")
    if p.returncode:
        logging.getLogger("quire").warning("Z-Library search setup failed:\n%s", "\n".join(said))
        raise QuireError("Setting up the Z-Library search didn't finish. Check your internet connection, then try again. It carries on where it stopped.")
    job.finish("Z-Library search", True)


def _run(command, given, timeout, env):
    """Run the bridge. On a Mac, whatever it started and left behind ends with it."""
    if os.name == "nt":
        return subprocess.run(command, input=given, capture_output=True, text=True, encoding="utf-8", timeout=timeout,
            env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8", env=env, process_group=0) as p:
        try:
            out, err = p.communicate(given, timeout)
        finally:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):  # nothing was left
                pass
    return subprocess.CompletedProcess(command, p.returncode, out, err)


class Gone(Exception):
    """The program that keeps the connection didn't start, or ended by itself."""


class Session:
    """session.py, running beside Quire with one signed-in connection. Several searches can use it at once."""

    def __init__(self, env: dict[str, str]):
        self.env = env
        self._lock, self._waiting, self._count = threading.Lock(), {}, 0
        hidden = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"process_group": 0}
        try:
            self._p = subprocess.Popen([str(setup_search.PYTHON), "-X", "utf8", str(SESSION)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL, cwd=setup_search.SERVER, env=env, **hidden)
        except OSError as e:
            raise Gone from e
        self._idle = None
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self) -> None:
        for line in self._p.stdout:
            try:
                answer = json.loads(line)
            except ValueError:
                continue
            with self._lock:
                waiting = self._waiting.pop(answer.get("id"), None)
            if waiting:
                waiting.put(answer)
        self._p.wait()
        with self._lock:
            waiting, self._waiting = self._waiting, None
        for one in waiting.values():
            one.put(None)

    @property
    def open(self) -> bool:
        return self._waiting is not None and self._p.poll() is None

    def ask(self, operation: str, args: dict, timeout: float) -> dict:
        answer: queue.Queue = queue.Queue()
        with self._lock:
            if self._waiting is None:
                raise Gone
            self._count += 1
            self._waiting[self._count] = answer
            if self._idle:
                self._idle.cancel()
            self._idle = threading.Timer(IDLE, self.close)
            self._idle.daemon = True
            self._idle.start()
            try:
                self._p.stdin.write(json.dumps({"id": self._count, "operation": operation, "args": args}).encode() + b"\n")
                self._p.stdin.flush()
            except (OSError, ValueError) as e:
                raise Gone from e
        try:
            got = answer.get(timeout=timeout)
        except queue.Empty:
            self.close()  # it may be stuck, so the next search starts afresh
            raise subprocess.TimeoutExpired("session.py", timeout) from None
        if got is None:
            raise Gone
        return got

    def close(self) -> None:
        """It ends by itself once nobody can write to it any more."""
        if self._idle:
            self._idle.cancel()
        try:
            self._p.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            self._p.wait(3)
        except subprocess.TimeoutExpired:
            self._p.kill()


_session: Session | None = None
_starting = threading.Lock()


def shut_session() -> None:
    global _session
    with _starting:
        old, _session = _session, None
    if old:
        old.close()


atexit.register(shut_session)


def _open_session(env: dict[str, str]) -> Session:
    """The connection that is open for this login, or a new one."""
    global _session
    if not SESSION.is_file() or not setup_search.PYTHON.is_file():
        raise Gone
    with _starting:
        if _session and (not _session.open or _session.env != env):
            old, _session = _session, None
            old.close()
        _session = _session or Session(env)
        return _session


class ZLibraryMCP(BookSource):
    def __init__(self, ident, given):
        _block(given, "the MCP source", ("type", "source", "env", "agents"), ("name",))
        self.id, self.name = ident, " ".join(str(given["name"]).split())[:60]
        self.source = given.get("source", "zlibrary")
        if self.source != "zlibrary":
            raise QuireError("This searches Z-Library only.")
        self.home = "https://github.com/rookslog/zlibrary-mcp"
        self._env = _texts(given.get("env"), "env")
        self._problem = ""
        self.needs_login = False
        self.email = self._password = ""  # a login typed into Quire comes before one in the settings

    def _login(self):
        """The password is only read once it is needed: on a Mac, reading it may bring up a question."""
        if self.needs_login:
            raise QuireError(f"{self.name} {MESSAGES['login']}")
        if not self.email:
            return self._env
        self._password = self._password or mail.load_password(VAULT) or ""
        if not self._password:
            raise QuireError(f"{self.name} {MESSAGES['login']}")
        return {**self._env, "ZLIBRARY_EMAIL": self.email, "ZLIBRARY_PASSWORD": self._password}

    def _call(self, operation, args):
        if self._problem:
            raise QuireError(self._problem)
        node = find_program("node")
        if not node:
            raise NeedsSetup(f"{self.name} {MESSAGES['setup']}")
        env = {**os.environ, **self._login()}
        timeout = 200 if operation == "download" else 85
        try:
            try:
                kept = {**env, "DEBUG": "0", "ZLIBRARY_DEBUG": "0", "NLTK_DATA": str(setup_search.SERVER / ".nltk_data")}
                result = subprocess.CompletedProcess(SESSION, 0, json.dumps(_open_session(kept).ask(operation, args, timeout)))
            except Gone:  # the longer way round, which signs in each time
                result = _run([node, str(BRIDGE)], json.dumps({"operation": operation, "source": self.source, "args": args}), timeout, env)
        except subprocess.TimeoutExpired:
            raise QuireError(f"{self.name} {MESSAGES['timeout']}") from None
        except OSError:
            raise NeedsSetup(f"{self.name} {MESSAGES['setup']}") from None
        try:
            response = json.loads(result.stdout)
            if result.returncode or not isinstance(response, dict):
                raise ValueError
            if response.get("ok") is not True:
                code = response.get("code")
                logging.getLogger("quire").info("Z-Library %s: %s, %s", operation, code, response.get("kind", "no more is known"))
                raise (NeedsSetup if code in ("setup", "node") else QuireError)(f"{self.name} {MESSAGES.get(code, MESSAGES['upstream'])}")
            data = response["data"]
            if not isinstance(data, dict):
                raise ValueError
            return data
        except (ValueError, KeyError):
            raise QuireError(f"{self.name} {MESSAGES['protocol']}") from None

    def search(self, query):
        args = {"query": query, "count": 30}
        data = self._call("search", args)
        if not isinstance(data.get("books"), list):
            raise QuireError(f"{self.name} {MESSAGES['protocol']}")
        out = []
        for b in data["books"][:30]:
            if not isinstance(b, dict):
                continue
            title, fmt = b.get("title") or b.get("name"), str(b.get("extension") or b.get("format") or "").lower()
            if not title or fmt not in BOOK_EXTS or not (b.get("md5") or b.get("id") and (b.get("hash") or b.get("book_hash"))):
                continue
            people = b.get("authors") or b.get("author") or []
            if isinstance(people, str):
                people = split_authors(people)
            if not isinstance(people, list):
                people = []
            people = [str(p.get("name", "") if isinstance(p, dict) else p) for p in people]
            page = str(b.get("url") or "")
            page = _link(self.home, page) if urlsplit(page).scheme in ("https", "http") else ""
            out.append(Found(str(title), people, str(b.get("language") or ""), str(b.get("description") or "")[:300],
                format=fmt, size=_bytes(str(b.get("filesize") or b.get("size") or "")), page=page, where=json.dumps(b), rating=rating(b.get("rating"))))
        return out

    def fetch(self, book, dest, progress):
        # Only accept the file this invocation wrote inside its own temporary directory.
        with tempfile.TemporaryDirectory(prefix="quire-mcp-", dir=dest.parent) as folder:
            data = self._call("download", {"bookDetails": json.loads(book.where), "outputDir": folder, "process_for_rag": False})
            path = Path(str(data.get("file_path") or "")).resolve()
            if not path.is_relative_to(Path(folder).resolve()) or not path.is_file():
                raise QuireError(f"{self.name} did not return a file in its download folder.")
            if path.stat().st_size > MAX_BOOK:
                raise QuireError("That file is too large.")
            shutil.copyfile(path, dest)
            progress(1.0)


def rating(value):
    """Only a finite, supplied score on the five-star scale; unknown is never zero."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    return round(number, 2) if math.isfinite(number) and 0 <= number <= 5 else None


def configured():
    """Load just Z-Library. Old catalogue settings cannot enable another search provider."""
    file = Path(os.environ.get("QUIRE_CUSTOM_SOURCES_FILE") or Path(__file__).resolve().parents[1] / "quire_sources.json")
    beside = _dotenv(file.with_name(".env"))
    def known(name):
        value = os.environ.get(name) or beside.get(name)
        if not value and name in ("ZLIB_EMAIL", "ZLIB_PASSWORD", "ZLIBRARY_EMAIL", "ZLIBRARY_PASSWORD"):
            return ""  # Quire asks for it
        if not value:
            raise QuireError(f"Z-Library configuration needs {name}.")
        return value
    env = {}
    for official, old in (("ZLIBRARY_EMAIL", "ZLIB_EMAIL"), ("ZLIBRARY_PASSWORD", "ZLIB_PASSWORD"), ("ZLIBRARY_EAPI_DOMAIN", "ZLIBRARY_EAPI_DOMAIN")):
        value = os.environ.get(official) or os.environ.get(old) or beside.get(official) or beside.get(old)
        if value:
            env[official] = value
    def signed_in(source):
        source._env = {k: v for k, v in source._env.items() if v}
        source.email = saved_email()
        source.needs_login = not source.email and not {"ZLIBRARY_EMAIL", "ZLIBRARY_PASSWORD"} <= set(source._env)
        return source
    fallback = signed_in(ZLibraryMCP("zlibrary", {"name": "Z-Library", "env": env}))
    if not file.exists():
        return fallback
    try:
        entries = json.loads(file.read_text(encoding="utf-8-sig"))
        if not isinstance(entries, list):
            raise ValueError
        entry = next((x for x in entries if isinstance(x, dict) and x.get("type") == "zlibrary_mcp" and x.get("source", "zlibrary") == "zlibrary"), None)
        if entry is not None:
            given = _filled(entry, known)
            given["env"] = env | _texts(given.get("env"), "env")
            return signed_in(ZLibraryMCP("zlibrary", given))
    except (OSError, ValueError, RecursionError, QuireError):
        fallback._problem = "Z-Library configuration could not be read. Check quire_sources.json and its environment variables."
        logging.getLogger("quire").warning(fallback._problem)
    return fallback
