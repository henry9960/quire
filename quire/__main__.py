"""Start Quire: python -m quire [--library FOLDER] [--browser] [--port N]"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import logging.handlers
import os
import secrets
import socket
import sqlite3
import sys
import threading
import time
import webbrowser
from pathlib import Path

HOME = Path.home() / ".quire"
MAC = sys.platform == "darwin"
if MAC:
    from . import mac
CONSOLE = sys.stderr is not None and sys.stdout is not None and (not MAC or mac.seen())  # asked now, because pywebview puts stand-ins there later


def agent_file(library: Path) -> Path:
    return HOME / f"agent-{hashlib.sha256(str(library).casefold().encode()).hexdigest()[:12]}.json"


def claim(library: Path):
    """Hold a lock so two copies of Quire never write to one library."""
    path = library / ".quire" / "lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+b")
    try:
        if sys.platform == "win32":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def alert(text: str) -> None:
    if CONSOLE:
        print(text, file=sys.stderr)
    elif sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "Quire", 0x40)
    elif MAC:
        mac.alert(text)


class Parser(argparse.ArgumentParser):
    def error(self, message):  # there may be no console to print it on
        alert(f"Quire doesn't understand how it was started: {message}")
        raise SystemExit(2)


def show_window(process: int) -> bool:
    """Bring another Quire's window to the front."""
    if MAC:
        return mac.show_window(process)
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes
    user32, window = ctypes.windll.user32, None
    user32.FindWindowExW.restype = wintypes.HWND
    user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    while window := user32.FindWindowExW(None, window, None, "Quire"):
        owner, window = wintypes.DWORD(), wintypes.HWND(window)
        user32.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value == process:
            if user32.IsIconic(window):
                user32.ShowWindow(window, 9)
            user32.SetForegroundWindow(window)
            return True
    return False


def show_open(agents: Path) -> bool:
    """Show the Quire that wrote this file, unless it turns out to be closing."""
    try:
        shown = show_window(json.loads(agents.read_text(encoding="utf-8"))["process"])
    except (OSError, ValueError, KeyError, TypeError):
        return False
    time.sleep(1.5)
    return shown


def window_place(width: int = 1280, height: int = 840) -> dict:
    """A size and place that fit the screen, whatever its size and scaling."""
    if MAC:
        return mac.window_place(width, height)
    if sys.platform != "win32":
        return {"width": width, "height": height}
    import ctypes
    from ctypes import wintypes
    user32, area = ctypes.windll.user32, wintypes.RECT()
    user32.SetProcessDPIAware()
    if not user32.SystemParametersInfoW(0x30, 0, ctypes.byref(area), 0):
        return {"width": width, "height": height}
    scale = user32.GetDpiForSystem() / 96
    left, top, wide, high = (n / scale for n in (area.left, area.top, area.right - area.left, area.bottom - area.top))
    w, h = min(width, wide), min(height, high)
    return {"width": int(w), "height": int(h), "x": int(left + (wide - w) / 2), "y": int(top + (high - h) / 2),
            "maximized": wide < width + 40 or high < height + 40}


def listen(port: int = 0, usual: int | None = None) -> socket.socket:
    """A place to listen on: the port that was asked for, or else the usual one, or else one that is free."""
    tries = [port] if port else [*([usual] if usual else [secrets.choice(range(21000, 32000)) for _ in range(8)]), 0]
    for n, one in enumerate(tries, 1):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if os.name == "posix":  # what is left of the connections of a moment ago doesn't count. On Windows this would let two programs share a port
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", one))
            return sock
        except (OSError, OverflowError):
            sock.close()
            if n == len(tries):
                raise
    raise OSError("no port is free")


def main(argv=None) -> int:
    handler = logging.NullHandler()
    try:
        HOME.mkdir(exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(HOME / "quire.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    except OSError:
        pass  # a log that can't be written is no reason not to start
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        if MAC:
            os.environ.pop("__PYVENV_LAUNCHER__", None)  # Quire.app sets it for this Python only, not for programs it starts
        return start(argv)
    except Exception as e:
        logging.exception("Quire couldn't start")
        alert(f"Quire couldn't start.\n\n{e}\n\nThe details are in {HOME / 'quire.log'}.")
        return 1


def start(argv) -> int:
    parser = Parser(prog="quire", description="A local ebook library with Kindle transfer.")
    parser.add_argument("--library", type=Path, default=Path.home() / "Quire Library", help="where the books are kept")
    parser.add_argument("--browser", action="store_true", help="use your web browser instead of a window")
    parser.add_argument("--port", type=int, default=0, help="a fixed port (normally chosen automatically)")
    parser.add_argument("--no-open", action="store_true", help="print the address and don't open anything")
    parser.add_argument("--no-usb", action="store_true", help="leave plugged-in devices alone and use only folders you add")
    # "D:\\my books\\" on a Windows command line arrives with a stray quote, and whatever follows it in the same piece.
    given = []
    for piece in sys.argv[1:] if argv is None else argv:
        head, quote, rest = piece.partition('"')
        given += [head, *rest.split()] if quote else [piece]
    args = parser.parse_args(given)
    if not 0 <= args.port <= 65535:
        parser.error(f"{args.port} is not a port. Use a number from 1024 to 65535.")

    from waitress import create_server

    from . import classics
    from .devices.manager import DeviceManager
    from .library import Library
    from .server import MAX_REQUEST, create_app
    from .service import Service
    from .util import QuireError

    library = args.library.expanduser().absolute()
    # In a browser there is no window to go back to, so the address is kept for the next start.
    note = HOME / f"open-{hashlib.sha256(str(library).casefold().encode()).hexdigest()[:12]}"
    for_agents, shown = agent_file(library), False
    try:
        lock, end = claim(library), time.monotonic() + 12
        while lock is None and time.monotonic() < end:
            if note.is_file() or (shown := show_open(for_agents)) and for_agents.is_file():
                break
            # The other Quire is on its way out, so its place is free in a moment.
            time.sleep(0.3)
            lock = claim(library)
    except OSError as e:
        logging.exception("the library folder can't be used")
        alert(f"Quire can't use the library folder {library}. If it's on another drive, check that the drive is connected.\n\n{e}")
        return 1
    if lock is None:
        try:
            webbrowser.open(note.read_text(encoding="utf-8"))
        except OSError:
            if not shown:
                alert("Quire is already open with this library.")
        return 1
    note.unlink(missing_ok=True)
    try:
        lib = Library(library)
        only_folders = DeviceManager(lambda: lib.setting("folders", []), mtp=False, drives=False) if args.no_usb else None
        service = Service(lib, devices=only_folders)
    except (QuireError, OSError) as e:
        alert(f"Quire can't open the library at {library}.\n\n{e}")
        return 1
    except sqlite3.Error as e:
        logging.exception("the catalogue can't be opened")
        private = library / ".quire"
        alert(f"The catalogue of this library is damaged ({e}). Your book files are not affected.\n\n"
              f"Quire keeps daily copies of the catalogue in {private / 'backups'}. To go back to one, rename library.db in "
              f"{private}, delete library.db-wal and library.db-shm if they are there, copy the newest file from backups "
              "into that folder and name it library.db.")
        return 1

    window_box: list = []
    stop = threading.Event()

    def pick_folder():
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None) or webview.FOLDER_DIALOG
        chosen = window_box[0].create_file_dialog(kind) if window_box else None
        return chosen[0] if chosen else None

    use_window = not (args.browser or args.no_open)
    if use_window:
        try:
            import webview
        except Exception:
            logging.exception("no window support; using the browser")
            use_window = False
    # Browsers share cookies between all servers on 127.0.0.1, so there Quire goes by a name of its own.
    # The button that saves pages from a browser has this address in it, so it stays the same from one start to the next.
    known = lib.setting("address", {})
    name = known.get("name") or secrets.token_hex(4)
    host = "127.0.0.1" if use_window else f"quire-{name}.localhost"
    agent = secrets.token_urlsafe(32)
    app = create_app(service, pick_folder=pick_folder if use_window else None, host=host,
                     quit_app=None if use_window else stop.set, agent_token=agent)
    if not lib.ids(""):
        classics.fetch()  # the guide opens in a moment
    try:
        sock = listen(args.port, known.get("port"))
    except (OSError, OverflowError) as e:
        service.close()
        lock.close()
        alert(f"Port {args.port} is in use by another program. Start Quire without --port and it finds a free one.\n\n{e}")
        return 1
    if not known.get("port") and not args.port:
        lib.set_setting("address", {"port": sock.getsockname()[1], "name": name})
    service.fetch_ahead()
    server = create_server(app, sockets=[sock], threads=8, max_request_body_size=MAX_REQUEST, ident=None)
    address = f"http://{host}:{sock.getsockname()[1]}/?t={app.config['TOKEN']}"
    closed = threading.Event()

    def serve():
        try:
            server.run()
        except OSError:  # a Mac complains when what it was listening to is closed
            if not closed.is_set():
                raise

    thread = threading.Thread(target=serve, name="server", daemon=True)
    thread.start()
    # Where Quire's MCP finds this window. Its key opens only what an assistant may do.
    for_agents.write_text(json.dumps({"port": sock.getsockname()[1], "host": host, "token": agent, "process": os.getpid()}), encoding="utf-8")
    no_window = False

    def tidy():
        if closed.is_set():
            return
        closed.set()
        note.unlink(missing_ok=True)
        for_agents.unlink(missing_ok=True)
        server.close()
        server.task_dispatcher.shutdown(timeout=2)  # pages that are still being answered use the library
        stopped = service.close(busy=bool(server.task_dispatcher.threads))
        lock.close()
        if not stopped:
            logging.warning("some work did not stop in time")
            logging.shutdown()
            os._exit(0)

    try:
        if use_window:
            try:
                if sys.platform == "win32":  # a taskbar button of its own, not Python's
                    import ctypes
                    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Quire")
                window_box.append(webview.create_window("Quire", address, min_size=(760, 520), background_color="#262626", **window_place()))
                webview.settings["ALLOW_DOWNLOADS"] = True
                if MAC:
                    mac.settle_in(window_box[0], tidy)
                webview.start(private_mode=True, icon=str(Path(__file__).parent / "static" / ("quire.icns" if MAC else "quire.ico")))
            except Exception:
                logging.exception("the window couldn't open; using the browser")
                no_window = True
        else:
            print(f"Quire is running at {address}\nPress Ctrl+C to stop.", flush=True)
            if not args.no_open:
                note.write_text(address, encoding="utf-8")
                webbrowser.open(address)
            while not stop.wait(0.5) and thread.is_alive():
                pass
    except KeyboardInterrupt:
        pass
    finally:
        tidy()
    return start([*given, "--browser"]) if no_window else 0


if __name__ == "__main__":
    sys.exit(main())
