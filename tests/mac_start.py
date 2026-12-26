"""Tries "Start Quire.command" on a real Mac that has never seen Quire. The Mac workflow runs it; pytest doesn't.

python tests/mac_start.py PICTURES   It uses the real home folder, because that is where macOS starts apps from, so it refuses one that has Quire."""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
HOME, pictures = Path.home() / ".quire", Path(sys.argv[1]).absolute()
SHORT = {**os.environ, "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}  # what Finder gives


def until(work, wait=60, what=""):
    end = time.monotonic() + wait
    while not (got := work()):
        assert time.monotonic() < end, f"waited {wait} seconds for {what}"
        time.sleep(0.3)
    return got


def picture(name):
    subprocess.run(["screencapture", "-x", str(pictures / f"{name}.png")], timeout=20)


def answering(library):
    """The open Quire with this library, once its page answers."""
    from quire.__main__ import agent_file
    try:
        d = json.loads(agent_file(library).read_text(encoding="utf-8"))
        ask = urllib.request.Request(f"http://127.0.0.1:{d['port']}/api/sources", headers={"Host": f"{d['host']}:{d['port']}", "X-Quire-Agent": d["token"]})
        return d if urllib.request.urlopen(ask, timeout=5).status == 200 else None
    except (OSError, ValueError):
        return None


def alive(process):
    return subprocess.run(["ps", "-p", str(process)], capture_output=True).returncode == 0


def about(process):
    return subprocess.run(["lsappinfo", "info", "-only", "name,bundleid,bundlepath,pid", f"#{process}"], capture_output=True, text=True).stdout


def in_front():
    front = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True).stdout.strip()
    return subprocess.run(["lsappinfo", "info", "-only", "pid", front], capture_output=True, text=True).stdout


def close(process, library):
    from AppKit import NSRunningApplication

    from quire.__main__ import agent_file
    assert NSRunningApplication.runningApplicationWithProcessIdentifier_(process).terminate()
    until(lambda: not alive(process), 20, "Quire to close")
    assert not agent_file(library).exists(), "Quire ended without tidying up"


def main():
    assert sys.platform == "darwin" and not HOME.exists(), f"{HOME} is already there"
    from bench import story

    from quire.library import Library
    room = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "a folder"
    app, library = room / "Quire's app", room / "sample library"
    shutil.copytree(ROOT, app, ignore=shutil.ignore_patterns(".git", ".t", "node_modules", "__pycache__"))
    lib = Library(library)
    for n, (title, author) in enumerate((("The Lamp Room", "Ada Quill"), ("Green Tea", "Tom Reed"), ("A Long Way Down the River", "Ada Quill"))):
        lib.add_file(story(room / f"{n}.epub", [("One", ["The boat came in late."] * 30), ("Two", ["It left early."] * 30)], title, author))
    start = [str(app / "Start Quire.command"), "--no-usb", "--library", str(library)]

    print("- first start, with a second one while it is being set up", flush=True)
    began = time.monotonic()
    first = subprocess.Popen(start, env=SHORT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    until((HOME / "env").exists, 30, "the environment")
    second = subprocess.run(start, env=SHORT, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    print(second.stdout, flush=True)
    assert second.returncode == 1 and "already being set up" in second.stdout
    out = first.communicate(timeout=300)[0]
    print(out, f"set up in {time.monotonic() - began:.0f} s", flush=True)
    assert first.returncode == 0 and "window of its own" in out
    quire = until(lambda: answering(library), 60, "the page")
    print(about(quire["process"]), subprocess.run(["ps", "-o", "pid,ppid,command", "-p", str(quire["process"])], capture_output=True, text=True).stdout, flush=True)
    assert '"Quire"' in about(quire["process"])
    time.sleep(5)
    picture("started")

    print("- second start, with something else in front", flush=True)
    subprocess.run(["open", "-a", "Calculator"], check=True)
    until(lambda: str(quire["process"]) not in in_front(), 20, "another app in front")
    again = subprocess.run(start, env=SHORT, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    assert again.returncode == 0, again.stdout + again.stderr
    until(lambda: str(quire["process"]) in in_front(), 20, f"Quire in front of {in_front()}")
    assert answering(library)["process"] == quire["process"]
    picture("second-start")
    # Until the second start has ended, it would take the place of a Quire that closes.
    until(lambda: subprocess.run(["pgrep", "-f", "start_quire.py"], capture_output=True, text=True).stdout.split() == [str(quire["process"])], 20, "the second start to end")
    close(quire["process"], library)

    print("- double-clicked in Finder, then opened from the Dock", flush=True)
    usual = Path.home() / "Quire Library"
    for what in (app / "Start Quire.command", HOME / "Quire.app"):
        subprocess.run(["open", str(what)], check=True)
        quire = until(lambda: answering(usual), 60, f"the page after opening {what.name}")
        time.sleep(3)
        picture(what.stem.replace(" ", "-"))
        close(quire["process"], usual)

    print("- in a browser, after requirements.txt changed", flush=True)
    with open(app / "requirements.txt", "a", encoding="utf-8") as f:
        f.write("# changed\n")
    p = subprocess.Popen([*start, "--browser"], env={**SHORT, "BROWSER": "/usr/bin/true"}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    lines = [p.stdout.readline() for _ in range(2)]
    print("".join(lines), flush=True)
    assert "Setting up" in lines[0] and "http://quire-" in lines[1]
    until(lambda: answering(library), 20, "the page")
    p.send_signal(signal.SIGINT)
    assert p.wait(20) == 0 and (HOME / "env" / "installed.txt").read_bytes() == (app / "requirements.txt").read_bytes()

    print("- a half-made environment", flush=True)
    shutil.rmtree(next((HOME / "env" / "lib").glob("python*/site-packages/pip")))
    p = subprocess.run([start[0], "--help"], env=SHORT, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
    assert p.returncode == 0 and "Setting up" in p.stdout and "--library" in p.stdout, p.stdout + p.stderr

    print("- on a Mac without Python", flush=True)
    bare, text = room / "bare", (app / "Start Quire.command").read_text(encoding="utf-8")
    for place in ("/Library/Frameworks", "/opt/homebrew", "/usr/local"):
        text = text.replace(place, str(room / "none"))
    alone = app / "Without Python.command"
    alone.write_text(text, encoding="utf-8")
    alone.chmod(0o755)
    bare.mkdir()
    p = subprocess.run([str(alone), "--help"], env={**SHORT, "HOME": str(bare)}, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
    print(p.stdout, p.stderr, flush=True)
    assert p.returncode == 0 and "Fetching Python" in p.stdout and "--library" in p.stdout
    assert (bare / ".quire" / "env" / "bin" / "python").resolve().is_relative_to((bare / ".quire" / "python").resolve())
    alone.unlink()

    print("- its folder has moved", flush=True)
    app.rename(room / "moved")
    subprocess.run(["open", str(HOME / "Quire.app")], check=True)
    told = until(lambda: subprocess.run(["pgrep", "-f", "display alert"], capture_output=True, text=True).stdout.split(), 20, "the message")
    time.sleep(1)
    picture("moved")
    os.kill(int(told[0]), signal.SIGTERM)
    (room / "moved").rename(app)
    for report in (Path.home() / "Library/Logs/DiagnosticReports").glob("*ython*"):
        print(report.name, report.read_text(errors="replace")[:6000], flush=True)
        raise SystemExit("Quire crashed")
    print("all good", flush=True)


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        picture("wrong-start")
        for log in HOME.glob("quire.log"):
            print(log.read_text(encoding="utf-8")[-4000:], flush=True)
        raise
