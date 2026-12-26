"""What makes Quire an app of its own on a Mac: its name, menus, alerts and a clean end. `python -m quire.mac` makes Quire.app."""
from __future__ import annotations

import functools
import os
import plistlib
import shlex
import ssl
import sys
import threading
from pathlib import Path

from . import __version__

SHOW = "Quire.show"  # sent to a Quire that is already open, with its process number
SETTINGS = "document.querySelector('dialog[open], #reader:not([hidden])') || document.querySelector('#settings').click()"
SCRIPT = """#!/bin/sh
# Opens Quire from the Dock, without Terminal. Start Quire.command writes this file again when something in it changes.
app={app}
env={env}
say() {{ osascript -e 'on run argv' -e 'display alert "Quire" message (item 1 of argv)' -e 'end run' "$1"; exit 1; }}
if [ "$1" = --from ]; then cd "$2"; PATH=$3; shift 3; fi
# An app started from Finder or the Dock isn't told where Homebrew keeps its programs.
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin"
head -c 1 "$app/start_quire.py" >/dev/null 2>&1 || say "Quire can't open its own folder, $app. If you moved it, double-click Start Quire.command there. If your Mac is keeping Quire out, allow it in System Settings, Privacy & Security, Files and Folders."
cmp -s "$app/requirements.txt" "$env/installed.txt" && [ -x "$env/bin/python" ] || exec open "$app/Start Quire.command"
export __PYVENV_LAUNCHER__="$env/bin/python"
exec {python} "$app/start_quire.py" "$@"
"""


def make_app(app: Path, home: Path) -> Path:
    """Write Quire.app, which starts the copy of Quire in this folder. What is already right is left alone."""
    env, bundle = home / "env", home / "Quire.app" / "Contents"
    # Python's own windowed program, started from inside Quire.app, goes by Quire's name. Some Pythons don't have one.
    windowed = Path(sys.base_prefix) / "Resources" / "Python.app" / "Contents" / "MacOS" / "Python"
    link = bundle / "MacOS" / "python"
    python = link if windowed.is_file() else env / "bin" / "python"
    info = {
        "CFBundleName": "Quire", "CFBundleDisplayName": "Quire", "CFBundleIdentifier": "local.quire.app", "CFBundleExecutable": "Quire",
        "CFBundleIconFile": "Quire", "CFBundlePackageType": "APPL", "CFBundleShortVersionString": __version__, "CFBundleVersion": __version__,
        "LSMinimumSystemVersion": "13.0", "LSArchitecturePriority": ["arm64", "x86_64"], "NSHighResolutionCapable": True,
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        "NSRemovableVolumesUsageDescription": "Quire copies books to and from your Kindle.",
    }
    script = SCRIPT.format(app=shlex.quote(str(app)), env=shlex.quote(str(env)), python=shlex.quote(str(python)))
    for name, data in (("Info.plist", plistlib.dumps(info)), ("Resources/Quire.icns", (app / "quire" / "static" / "quire.icns").read_bytes()),
                       ("MacOS/Quire", script.encode())):
        file = bundle / name
        file.parent.mkdir(parents=True, exist_ok=True)
        if not file.is_file() or file.read_bytes() != data:
            new = file.with_name(f"{file.name}.{os.getpid()}")
            new.write_bytes(data)
            new.chmod(0o755 if name == "MacOS/Quire" else 0o644)
            new.replace(file)
    if python == link and not (link.is_symlink() and os.readlink(link) == str(windowed)):
        link.unlink(missing_ok=True)
        link.symlink_to(windowed)
    return bundle.parent


def prepare() -> None:
    os.environ.pop("__PYVENV_LAUNCHER__", None)  # meant for this Python only, not for programs it starts
    # Python from python.org has no list of trusted websites until a script beside it has been run. macOS has one.
    known, own = ssl.get_default_verify_paths(), Path("/etc/ssl/cert.pem")
    if not known.cafile and not (known.capath and any(Path(known.capath).iterdir())) and own.is_file():
        os.environ["SSL_CERT_FILE"] = str(own)


def seen() -> bool:
    """Whether what Quire prints can be read. An app started from Finder or the Dock prints to nowhere."""
    try:
        return os.fstat(sys.stderr.fileno()).st_rdev != os.stat(os.devnull).st_rdev
    except (OSError, ValueError):
        return True


def alert(text: str) -> None:
    from AppKit import NSAlert, NSApplication
    app, box = NSApplication.sharedApplication(), NSAlert.alloc().init()
    app.setActivationPolicy_(0)
    app.activateIgnoringOtherApps_(True)
    head, _, rest = text.partition("\n\n")
    box.setMessageText_(head)
    box.setInformativeText_(rest)
    box.runModal()


def show_window(process: int) -> bool:
    from AppKit import NSRunningApplication
    from Foundation import NSDistributedNotificationCenter
    other = NSRunningApplication.runningApplicationWithProcessIdentifier_(process)
    if other is None:
        return False
    NSDistributedNotificationCenter.defaultCenter().postNotificationName_object_userInfo_deliverImmediately_(SHOW, str(process), None, True)
    other.activateWithOptions_(3)  # all its windows, over whatever is in front
    return True


def window_place(width: int, height: int) -> dict:
    """In the middle of what the menu bar and the Dock leave free. A Mac counts from the bottom, pywebview from the top."""
    from AppKit import NSScreen
    screen = NSScreen.mainScreen()
    if screen is None:
        return {"width": width, "height": height}
    whole, free = screen.frame(), screen.visibleFrame()
    w, h = min(width, free.size.width), min(height, free.size.height)
    left = free.origin.x - whole.origin.x
    top = whole.origin.y + whole.size.height - free.origin.y - free.size.height
    return {"width": int(w), "height": int(h), "x": int(left + (free.size.width - w) / 2), "y": int(top + (free.size.height - h) / 2)}


@functools.cache
def _listener():
    import AppKit

    class QuireListener(AppKit.NSObject):
        def ready_(self, note):
            add_menus(self)

        def quitting_(self, note):
            self.tidy()

        def show_(self, note):
            app = AppKit.NSApplication.sharedApplication()
            app.unhide_(None)
            self.window.native.deminiaturize_(None)
            self.window.native.makeKeyAndOrderFront_(None)
            app.activateIgnoringOtherApps_(True)

        def settings_(self, item):  # not on this thread, which has to be free for the page to answer
            threading.Thread(target=self.window.evaluate_js, args=(SETTINGS,), daemon=True).start()

    return QuireListener.alloc().init()


def settle_in(window, tidy) -> None:
    """Before the window opens: take Python's name off the menus, and listen for a second start and for the end."""
    import AppKit
    from Foundation import NSDistributedNotificationCenter
    main = AppKit.NSBundle.mainBundle()
    (main.localizedInfoDictionary() or main.infoDictionary())["CFBundleName"] = "Quire"
    listener = _listener()
    listener.window, listener.tidy = window, tidy
    here = AppKit.NSNotificationCenter.defaultCenter()
    here.addObserver_selector_name_object_(listener, "ready:", AppKit.NSApplicationDidFinishLaunchingNotification, None)
    # Quit in the menu or the Dock, and shutting down the Mac, end the program without going back to start().
    here.addObserver_selector_name_object_(listener, "quitting:", AppKit.NSApplicationWillTerminateNotification, None)
    NSDistributedNotificationCenter.defaultCenter().addObserver_selector_name_object_(listener, "show:", SHOW, str(os.getpid()))


def add_menus(listener) -> None:
    """What pywebview's menus lack: Settings, Undo, Redo and the Window menu."""
    from AppKit import NSApplication, NSMenu, NSMenuItem
    app = NSApplication.sharedApplication()
    menus = [i.submenu() for i in app.mainMenu().itemArray()]

    def item(title, action, key):
        return NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)

    settings = item("Settings\u2026", "settings:", ",")
    settings.setTarget_(listener)
    menus[0].insertItem_atIndex_(NSMenuItem.separatorItem(), 1)
    menus[0].insertItem_atIndex_(settings, 2)
    edit = next((m for m in menus if m.indexOfItemWithTarget_andAction_(None, "paste:") >= 0), None)
    if edit is not None:
        for n, new in enumerate((item("Undo", "undo:", "z"), item("Redo", "redo:", "Z"), NSMenuItem.separatorItem())):
            edit.insertItem_atIndex_(new, n)
    window = NSMenu.alloc().initWithTitle_("Window")
    for new in (item("Minimize", "performMiniaturize:", "m"), item("Zoom", "performZoom:", ""), item("Close", "performClose:", "w")):
        window.addItem_(new)
    holder = item("Window", None, "")
    holder.setSubmenu_(window)
    app.mainMenu().addItem_(holder)
    app.setWindowsMenu_(window)


if __name__ == "__main__":
    make_app(Path(__file__).resolve().parents[1], Path.home() / ".quire")
