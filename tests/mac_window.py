"""Tries Quire's window on a real Mac: menus, shortcuts, panels and quitting. The Mac workflow runs it; pytest doesn't.

python tests/mac_window.py LIBRARY PICTURES   writes PICTURES/window.txt, which ends in "all good" or lists what went wrong."""
import json
import os
import queue
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
library, pictures = Path(sys.argv[1]).absolute(), Path(sys.argv[2]).absolute()
said, wrong, later, visited = [], [], queue.Queue(), []
CMD, SHIFT = 1 << 20, 1 << 17


def say(text):
    said.append(text)
    print(text, flush=True)
    (pictures / "window.txt").write_text("\n".join(said) + "\n", encoding="utf-8")


def on_main(work, wait=15):
    """Run this on the main thread, even while a panel is open there, and return what it gives."""
    got, done = [], threading.Event()

    def run():
        try:
            got.append(work())
        except Exception as e:
            got.append(e)
        done.set()
    later.put(run)
    if not done.wait(wait):
        raise TimeoutError("the main thread is stuck")
    if isinstance(got[0], Exception):
        raise got[0]
    return got[0]


def until(work, wait=10):
    end = time.monotonic() + wait
    while not (got := work()):
        if time.monotonic() > end:
            raise AssertionError(f"waited {wait} seconds for nothing")
        time.sleep(0.15)
    return got


def picture(name):
    subprocess.run(["screencapture", "-x", str(pictures / f"{name}.png")], timeout=20)


def checks():
    import webview
    from AppKit import NSApplication, NSEvent, NSKeyDown, NSKeyUp, NSPasteboard, NSPasteboardTypeString, NSScreen
    from webview.platforms.cocoa import BrowserView
    app = NSApplication.sharedApplication()
    window = until(lambda: webview.windows and webview.windows[0])
    assert window.events.loaded.wait(40), "the page never loaded"

    def js(script):  # not window.evaluate_js, which the page's security rules forbid
        got, done = [], threading.Event()
        view = BrowserView.instances[window.uid].webview
        on_main(lambda: view.evaluateJavaScript_completionHandler_(script, lambda value, error: (got.append((value, error)), done.set()) and None))
        assert done.wait(10), "the page doesn't answer"
        assert got[0][1] is None, got[0][1]
        return got[0][0]

    until(lambda: js("!!document.querySelector('#content [data-id]')"), 40)
    time.sleep(1)

    def key(char, code, flags=0, plain=None):
        for kind in (NSKeyDown, NSKeyUp):
            on_main(lambda kind=kind: app.postEvent_atStart_(NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
                kind, (0, 0), flags, time.monotonic(), window.native.windowNumber(), None, char, plain or char, False, code), False))
        time.sleep(0.4)

    def board(text=None):
        if text is None:
            return on_main(lambda: NSPasteboard.generalPasteboard().stringForType_(NSPasteboardTypeString))
        on_main(lambda: (NSPasteboard.generalPasteboard().clearContents(), NSPasteboard.generalPasteboard().setString_forType_(text, NSPasteboardTypeString)))

    def agree(p):
        """Press the panel's blue button with Return. The panel belongs to macOS, so only a real key press reaches it."""
        subprocess.run(["osascript", "-e", 'tell application "System Events" to key code 36'], check=True, capture_output=True, timeout=20)

    def panel(act, here=True):
        """What is open on top of the window, after doing this to it."""
        shown = until(lambda: on_main(lambda: app.modalWindow() and (app.modalWindow().className(), app.modalWindow())))
        time.sleep(1)
        on_main(lambda: act(shown[1])) if here else act(shown[1])
        until(lambda: on_main(lambda: app.modalWindow() is None))
        return str(shown[0])

    def names():
        menus = on_main(lambda: [(str(i.submenu().title()), [f"{j.title()}|{j.keyEquivalent()}" for j in i.submenu().itemArray()]) for i in app.mainMenu().itemArray()])
        say(f"  menus: {menus}")
        flat = [x for _, items in menus for x in items]
        for wanted in ("About Quire|", "Settings\u2026|,", "Quit Quire|q", "Undo|z", "Copy|c", "Paste|v", "Minimize|m", "Close|w"):
            assert wanted in flat, wanted

    def place():
        frame, free = on_main(lambda: (window.native.frame(), NSScreen.mainScreen().visibleFrame()))
        say(f"  window {frame}, free {free}")
        assert frame.origin.x >= free.origin.x and frame.origin.y >= free.origin.y - 1
        assert frame.origin.x + frame.size.width <= free.origin.x + free.size.width + 1 and frame.origin.y + frame.size.height <= free.origin.y + free.size.height + 1

    def search():
        assert js("document.querySelector('#search .keys').textContent") == "\u2318K"
        key("k", 40, CMD)
        assert js("document.activeElement.matches('#search input')")
        for char, code in (("t", 17), ("e", 14), ("a", 0)):
            key(char, code)
        assert js("document.activeElement.value") == "tea"

    def edit():
        key("a", 0, CMD)
        key("c", 8, CMD)
        assert board() == "tea", board()
        board("green")
        key("v", 9, CMD)
        assert js("document.activeElement.value") == "green"
        key("z", 6, CMD)
        value = js("document.activeElement.value")
        key("Z", 6, CMD | SHIFT)
        assert (value, js("document.activeElement.value")) == ("tea", "green"), value
        key("a", 0, CMD)
        key("x", 7, CMD)
        assert board() == "green" and js("document.activeElement.value") == ""
        js("document.activeElement.blur()")
        time.sleep(1)

    def paste_links():
        js("window.asked = []; const real = window.fetch; window.fetch = (u, o) => { asked.push(String(u?.url || u)); return String(u?.url || u).includes('/import/links') ? Promise.reject(new Error('not now')) : real(u, o); }; 1")
        board("https://example.com/an-essay")
        key("v", 9, CMD)
        until(lambda: js("asked.some(u => u.includes('/import/links'))"), 4)

    def pick_all():
        js("document.querySelector('#content [data-id]').focus()")
        key("a", 0, CMD)
        assert js("!document.querySelector('#actions').hidden"), "nothing was selected"
        key("\x7f", 51)
        until(lambda: js("asked.some(u => u.includes('/books/delete'))"), 4)
        until(lambda: js("[...document.querySelectorAll('#toasts button')].some(b => b.textContent === 'Undo' && (b.click(), true))"))
        until(lambda: js("!!document.querySelector('#content [data-id]')"))

    def settings():
        key(",", 43, CMD)
        until(lambda: js("!!document.querySelector('dialog[open]')"), 5)
        picture("settings")
        js("document.querySelector('dialog[open]').close()")

    def folder():
        js("window.picked = 0; fetch('/api/pick-folder', {method: 'POST', headers: {'X-Quire': '1', 'Content-Type': 'application/json'}, body: '{}'}).then(r => r.json()).then(r => { picked = r; }); 1")
        until(lambda: on_main(lambda: app.modalWindow()))
        time.sleep(1)
        picture("folder")
        say(f"  {panel(lambda p: p.cancel_(None))}")
        assert json.loads(until(lambda: js("picked && JSON.stringify(picked)"))) == {"available": True, "path": None}
        js("picked = 0; fetch('/api/pick-folder', {method: 'POST', headers: {'X-Quire': '1', 'Content-Type': 'application/json'}, body: '{}'}).then(r => r.json()).then(r => { picked = r; }); 1")
        until(lambda: on_main(lambda: app.modalWindow()))
        time.sleep(1)
        showing = on_main(lambda: app.modalWindow().directoryURL().path())
        panel(agree, here=False)
        got = json.loads(until(lambda: js('picked && JSON.stringify(picked)')))
        assert got["path"] == showing and Path(showing).is_dir(), (got, showing)

    def files():
        for accept in ("", ".epub,.azw3,.pdf", "image/*"):
            js(f"(() => {{ const i = document.createElement('input'); i.type = 'file'; i.accept = '{accept}'; document.body.append(i); i.click(); i.remove(); }})(); 1")
            say(f"  accept '{accept}': {panel(lambda p: p.cancel_(None))}")

    def saving():
        for act, here in ((lambda p: p.cancel_(None), True), (agree, False)):
            js("(() => { const a = document.createElement('a'); a.href = '/static/icon.svg'; a.download = 'quire-check.svg'; document.body.append(a); a.click(); a.remove(); })(); 1")
            panel(act, here)
        until(lambda: (Path.home() / "Downloads" / "quire-check.svg").is_file())

    def outside():
        js("import('/static/ui.js').then(m => m.openOutside('https://example.com/book')); 1")
        assert until(lambda: visited, 5) == ["https://example.com/book"], visited

    def clipboard():
        say(f"  secure: {js('isSecureContext')}, clipboard: {js('!!navigator.clipboard')}, {js('navigator.platform')}, {js('navigator.userAgent')}")
        js("window.copied = 0; navigator.clipboard.writeText('by script').then(() => { copied = 'yes'; }, e => { copied = String(e); }); 1")
        assert until(lambda: js("copied")) == "yes", js("copied")

    def reading():
        """A book on one long page: the wheel moves it, its place is kept, and a page seen before shows again."""
        js("""window.reader = 0; import('/static/reader.js').then(m => { const all = [...document.querySelectorAll('#content [data-id]')];
            return m.openReader(+(all[0]).dataset.id, () => {}).then(() => { reader = m; }); }).catch(e => { reader = String(e); }); 1""")
        assert until(lambda: js("reader && typeof reader"), 15) == "object", js("reader")
        shown = "(f => !!f && f.contentDocument?.readyState === 'complete' && !!f.contentDocument.getElementById('quire-style'))(document.querySelector('#reader iframe'))"
        until(lambda: js(shown))
        for by in (1, 1, 1, -1, -1, -1):
            js(f"reader.turn({by}); 1")
            time.sleep(0.6)
            assert js(shown), "a page is empty"
        js("document.querySelector('#reader .roller').click(); 1")
        until(lambda: js("!!document.querySelector('#reader .roll') && document.querySelector('#reader .roll').style.visibility !== 'hidden' && document.querySelectorAll('#reader .part:not(.waiting)').length"))
        time.sleep(1)
        sizes = "JSON.stringify([...document.querySelectorAll('#reader .part')].map(p => [p.offsetHeight, p.firstChild.contentDocument.body.innerText.length]).concat([[document.querySelector('#reader .roll').scrollHeight, document.querySelector('#reader .roll').clientHeight]]))"
        say(f"  parts: {js(sizes)}")
        picture("scroll")
        import Quartz
        view = BrowserView.instances[window.uid].webview
        top = "document.querySelector('#reader .roll').scrollTop"

        def wheel(by):
            frame = window.native.frame()
            e = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitPixel, 1, by)
            Quartz.CGEventSetLocation(e, (frame.origin.x + frame.size.width / 2, NSScreen.screens()[0].frame().size.height - frame.origin.y - frame.size.height / 2))
            view.scrollWheel_(NSEvent.eventWithCGEvent_(e))
        before = js(top)
        for _ in range(4):
            on_main(lambda: wheel(-120))
            time.sleep(0.1)
        time.sleep(1)
        say(f"  the wheel took it from {before} to {js(top)}")
        assert js(top) > before + 100
        js("reader.turn(1); 1")
        time.sleep(1.5)
        says = js("document.querySelector('#reader .says').innerText")
        say(f"  a screen further, {js(top)}, {says!r}")
        picture("scrolled")
        js("document.querySelector('#reader .roller').click(); 1")
        time.sleep(1.5)
        assert js(shown), "no page after scrolling"
        key("\x1b", 53)
        until(lambda: js("document.querySelector('#reader').hidden"), 5)

    def second_start():
        key("m", 46, CMD)
        until(lambda: on_main(lambda: window.native.isMiniaturized()))
        subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r}); from quire import mac; sys.exit(not mac.show_window({os.getpid()}))"], check=True, timeout=20)
        until(lambda: on_main(lambda: not window.native.isMiniaturized() and app.isActive() and window.native.isKeyWindow()))

    picture("library")
    for check in (names, place, search, edit, paste_links, pick_all, settings, folder, files, saving, outside, clipboard, reading, second_start):
        try:
            check()
            say(f"ok    {check.__name__}")
        except Exception as e:
            wrong.append(check.__name__)
            say(f"WRONG {check.__name__}: {type(e).__name__} {e}\n{traceback.format_exc(limit=-2)}")
            picture(f"wrong-{check.__name__}")
            try:
                on_main(lambda: app.modalWindow() and app.abortModal())
                js("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
            except Exception:
                pass
    say("all good" if not wrong else f"wrong: {json.dumps(wrong)}")
    threading.Timer(20, lambda: (say("Quit did not end Quire"), os._exit(3))).start()
    later.put(lambda: app.terminate_(None))


def guarded():
    try:
        checks()
    except BaseException:
        say(f"WRONG\n{traceback.format_exc()}")
        picture("wrong")
        os._exit(4)


if __name__ == "__main__":
    import faulthandler

    import webview  # noqa: F401 - here, because the main thread has to be the first to touch any of this
    from AppKit import NSApplication
    from Foundation import NSRunLoop, NSRunLoopCommonModes, NSTimer
    faulthandler.enable()
    NSApplication.sharedApplication()

    def beat(_):
        while not later.empty():
            later.get()()
    NSRunLoop.mainRunLoop().addTimer_forMode_(NSTimer.timerWithTimeInterval_repeats_block_(0.05, True, beat), NSRunLoopCommonModes)
    webbrowser.open = lambda url, *more: visited.append(url)
    threading.Thread(target=guarded, daemon=True).start()
    from quire.__main__ import main
    sys.exit(main(["--no-usb", "--library", str(library)]))
