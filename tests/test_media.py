"""Carry on walking, Sealed notes and Page clips."""
import io
import json
import re
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from bench import Bench, story
from PIL import Image, ImageDraw, ImageFont

from quire import mcp
from quire.booktext import BookText, Chapter, Passage
from quire.ideas import _ocr, _speech, clips, walking
from quire.server import create_app
from quire.util import QuireError

LONG = [f"On morning {n} the boat came in late, with letters for the keeper and nothing at all for her." for n in range(30)]
SCENES = [("One", ["The lamp room smelled of oil. Mr. Ferris kept the key.", "Nobody went up after dark.",
                   '<p>She counted the steps<sup><a href="ch3.xhtml#n1">12</a></sup> twice: ninety-one.<a href="ch3.xhtml#n2">[3]</a> It was 10<sup>2</sup> metres.</p>',
                   '<p><a href="ch3.xhtml#n4">4</a></p>', "* * *", *LONG]),
          ("Two", ["Anna Pell came on the Tuesday boat.", "She had the second key in her coat all along.", *LONG]),
          ("Three", ["The storm put the light out.", "Anna lit it again with the second key.", *LONG])]


@pytest.fixture
def bench(tmp_path, monkeypatch):
    monkeypatch.setattr(_ocr, "read", lambda path: "")
    b = Bench(tmp_path, on=("walking", "sealed", "clips"))
    yield b
    b.close()


@pytest.fixture
def lamp(bench):
    book = bench.add(story(bench.tmp / "a.epub", SCENES))
    bench.send(book)
    return book


# -- Carry on walking ---------------------------------------------------------------------
@pytest.fixture
def voice(monkeypatch):
    """A pretend voice: a tenth of a second for each word."""
    said = []

    class Speaker:
        def __init__(self, voice, speed, rate):
            self.rate = rate

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def say(self, text):
            said.append(text)
            return b"\x10\x20" * (self.rate // 10 * len(text.split()))
    monkeypatch.setattr(_speech, "Speaker", Speaker)
    monkeypatch.setattr(_speech, "voices", lambda: [{"id": "a", "name": "Ann", "language": "en-US"}, {"id": "b", "name": "Bea", "language": "en-GB"},
                                                    {"id": "f", "name": "Fay", "language": "fr-FR"}])
    return said


def listen(bench, web, book):
    job = web.post(f"/api/ideas/walking/{book}/make", json={}, expect=202)["job"]
    bench.done(bench.s.jobs.get(job["id"]))
    return web.get(f"/api/ideas/walking/{book}")["recordings"][0]


def test_audio_to_the_end_of_the_next_chapter(bench, lamp, voice, monkeypatch):
    monkeypatch.setattr("quire.ideas.walking.ESSAY", 1000)  # the story counts as a long book
    web = bench.client()
    assert web.get(f"/api/ideas/walking/{lamp}")["plan"]["about"] == "From the beginning to the end of Two"
    bench.read_to(lamp, "Nobody went up")
    bench.sync()
    plan = web.get(f"/api/ideas/walking/{lamp}")["plan"]
    assert plan["about"] == "From your Kindle place to the end of Two" and 5 < plan["minutes"] < 12
    r = listen(bench, web, lamp)
    assert voice[:3] == ["Nobody went up after dark.", "She counted the steps twice: ninety-one.", "It was 102 metres."]  # no footnote marks
    assert "Two" in voice and voice[-1] == LONG[-1] and "Three" not in voice and not any(s in ("* * *", "4") for s in voice)
    sound = web.get(f"/api/ideas/walking/audio/{r['id']}")
    assert len(sound.data) == r["size"] and sound.mimetype in ("audio/mpeg", "audio/wav")
    at = voice.index("Anna Pell came on the Tuesday boat.")
    seconds = json.loads(bench.lib.db.execute("SELECT marks FROM walking").fetchone()[0])[at][0]
    stop = web.post(f"/api/ideas/walking/audio/{r['id']}/stopped", json={"at": seconds + .1})
    assert stop["sentence"] == voice[at] and stop["chapter"] == "Two" and 30 < stop["percent"] < 40
    assert web.get(f"/api/ideas/walking/{lamp}")["recordings"][0]["stopped"] > 0
    assert bench.lib.kindle(lamp)["percent"] < 5  # nothing about the Kindle place changed
    out = bench.tmp / "phone"
    out.mkdir()
    name = web.post(f"/api/ideas/walking/audio/{r['id']}/save", json={"folder": str(out)})["name"]
    assert name.startswith("The Lamp Room, from your Kindle place") and (out / name).read_bytes() == sound.data
    web.post(f"/api/ideas/walking/audio/{r['id']}/save", json={"folder": "nowhere"}, expect=400)


def test_only_the_last_five_recordings_stay(bench, lamp, voice):
    web = bench.client()
    for _ in range(7):
        listen(bench, web, lamp)
    folder = bench.lib.private / "listen"
    assert len(web.get(f"/api/ideas/walking/{lamp}")["recordings"]) == 5 == len(list(folder.iterdir()))
    bench.lib.delete([lamp])
    bench.s.ideas.all["walking"].tidy()
    assert not list(folder.iterdir())


def test_voices_and_languages(bench, voice, monkeypatch):
    web, idea = bench.client(), bench.s.ideas.all["walking"]
    assert idea.voice("en-GB")["id"] == "b" and idea.voice("en")["id"] == "a" and idea.voice("cy") is None
    web.put("/api/ideas/walking/setup", json={"voices": {"en": "a"}, "speed": 2})
    assert idea.voice("en-GB")["id"] == "a" and web.get("/api/ideas/walking/setup")["speed"] == 2
    web.put("/api/ideas/walking/setup", json={"voices": {"en": "no such voice"}, "speed": 2}, expect=400)
    welsh = bench.add(story(bench.tmp / "w.epub", SCENES, "Yr Ystafell", language="cy"))
    assert web.get(f"/api/ideas/walking/{welsh}")["plan"].keys() == {"missing"}
    web.post(f"/api/ideas/walking/{welsh}/make", json={}, expect=400)
    assert web.post("/api/ideas/walking/sample", json={"voices": {"it": "a"}, "speed": 0}).data[:4] == b"RIFF"
    japanese = bench.s.text(bench.add(story(bench.tmp / "j.epub", [("\u4e00", ["\u30e9\u30f3\u30d7\u306e\u90e8\u5c4b\u3002\u8ab0\u3082\u3044\u306a\u3044\uff01\u5f7c\u5973\u306f\u6570\u3048\u305f\u3002" * 9])], "J")))
    assert idea.language({"language": ""}, japanese) == "ja"
    assert walking.sentences(  # without spaces
        "\u8ab0\u3082\u3044\u306a\u3044\uff01\u5f7c\u5973\u306f\u6570\u3048\u305f\u3002") == ["\u8ab0\u3082\u3044\u306a\u3044\uff01", "\u5f7c\u5973\u306f\u6570\u3048\u305f\u3002"]
    assert walking.sentences('\u201cGo up, Dr. Lane!\u201d she said. He went. J. Ferris watched.') == ["\u201cGo up, Dr. Lane!\u201d she said.", "He went.", "J. Ferris watched."]
    assert max(map(len, walking.sentences("word " * 5000))) <= 600


def test_cancelling_leaves_nothing(bench, lamp, voice, monkeypatch):
    go, started = threading.Event(), threading.Event()

    def slow(self, text):
        started.set()
        go.wait(5)
        return b"\0\0" * 100
    monkeypatch.setattr(_speech.Speaker, "say", slow)
    job = bench.client().post(f"/api/ideas/walking/{lamp}/make", json={}, expect=202)["job"]
    assert started.wait(5)
    bench.s.jobs.get(job["id"]).cancel()
    go.set()
    bench.done()
    assert bench.s.jobs.get(job["id"]).state == "cancelled"
    assert not list((bench.lib.private / "listen").iterdir()) and not bench.lib.db.execute("SELECT 1 FROM walking").fetchone()


def test_how_far_a_recording_goes(bench, monkeypatch):
    stretch = bench.s.ideas.all["walking"].stretch
    para = Passage(0, 0, "word " * 100, "p")
    book = lambda n, starts: BookText([para] * n, [Chapter(f"C{s}", s) for s in starts])  # noqa: E731
    assert stretch(book(30, [0, 10, 20]), None) == (0, 30, "From the beginning to the end of the book")  # an essay with headings
    monkeypatch.setattr("quire.ideas.walking.ESSAY", 1000)
    assert stretch(book(30, [0, 10, 20]), 3) == (3, 20, "From your Kindle place to the end of C10")
    assert stretch(book(30, [0, 10, 20]), 12)[1:] == (30, "From your Kindle place to the end of the book")
    assert stretch(book(5000, []), 0) == (0, 200, "From your Kindle place, about two hours of it")
    assert stretch(book(5000, [0, 1000]), 0) == (0, 200, "From your Kindle place to partway through C0")
    assert stretch(BookText([]), None) is None and stretch(BookText([Passage(0, 0, "The end.", "p")]), 0) is None
    part = book(30, [0, 10, 11, 20])
    part.passages[10] = Passage(0, 0, "Part Two", "h1")
    assert stretch(part, 3)[1] == 20  # a part's title page isn't a chapter


@pytest.mark.skipif(sys.platform != "win32" or not _speech.voices(), reason="no voice on this computer")
def test_a_real_voice(tmp_path):
    writer, path = _speech.sound_file(tmp_path / "a")
    with _speech.Speaker(_speech.voices()[0]["id"], 0, writer.rate) as s:
        sound = s.say("Nobody went up <after> dark & she knew it.")
    writer.write(sound)
    writer.close()
    assert 1 < len(sound) / 2 / writer.rate < 6 and path.stat().st_size > 5000
    with pytest.raises(QuireError), _speech.Speaker("HKEY_LOCAL_MACHINE\\SOFTWARE\\Nothing", 0, 24000):
        pass


@pytest.mark.skipif(sys.platform != "win32" or not _speech.voices(), reason="no voice on this computer")
@pytest.mark.parametrize("mode", [0, 2])
def test_windows_objects_on_any_kind_of_thread(tmp_path, mode):
    """In a program of its own, because the failure this looks for ends the program: a voice tried out while audio is being made."""
    picture = tmp_path / "words.png"
    im = Image.new("L", (900, 200), 255)
    ImageDraw.Draw(im).text((20, 60), "The lamp room smelled of oil", fill=0, font=ImageFont.load_default(48))
    im.save(picture)
    code = f"""
import ctypes, sys, threading
from pathlib import Path
from quire.ideas import _ocr, _speech
done = []
def work(n):
    ctypes.windll.ole32.CoInitializeEx(None, {mode})
    for _ in range(6):
        writer, path = _speech.sound_file(Path(sys.argv[1]) / f"s{{n}}")
        with _speech.Speaker(_speech.voices()[0]["id"], 0, writer.rate) as s:
            for text in ("One two three.", "Four five six.") * 5:
                sound = s.say(text)
                assert len(sound) > writer.rate
                writer.write(sound)
        writer.close()
    done.append(_ocr.read(Path(sys.argv[2])))
work(0)
threads = [threading.Thread(target=work, args=(n,)) for n in (1, 2, 3)]
[t.start() for t in threads]
[t.join(60) for t in threads]
assert len(done) == 4, done
assert not any(done) or all("lamp" in d for d in done), done
"""
    r = subprocess.run([sys.executable, "-B", "-c", code, str(tmp_path), str(picture)], cwd=Path(__file__).parents[1], capture_output=True, text=True, timeout=100)
    assert r.returncode == 0, r.stderr[-1500:]


def test_the_language_when_a_book_does_not_say_or_says_english(bench, voice):
    arabic = "\u0643\u0627\u0646 \u0627\u0644\u0645\u0635\u0628\u0627\u062d \u0645\u0636\u0627\u0621. \u0645\u0646 \u0647\u0646\u0627\u061f \u0644\u0627 \u0623\u062d\u062f. " * 9
    web, language = bench.client(), bench.s.ideas.all["walking"].language
    book = bench.add(story(bench.tmp / "ar.epub", [("\u0648\u0627\u062d\u062f", [arabic] * 5)], "\u0627\u0644\u0645\u0635\u0628\u0627\u062d", language="en"))
    assert web.get(f"/api/ideas/walking/{book}")["plan"].keys() == {"missing"}
    text = bench.s.text(book)
    assert [language({"language": given}, text) for given in ("", "und", "fa", "ar-EG")] == ["ar", "ar", "fa", "ar-EG"]
    english = bench.s.text(bench.add(story(bench.tmp / "e.epub", SCENES)))
    assert language({"language": "en-GB"}, english) == "en-GB" and language({"language": ""}, english) == "en"
    assert len(walking.sentences(arabic)) == 27


def test_a_voice_that_says_nothing_makes_no_recording(bench, lamp, voice, monkeypatch):
    monkeypatch.setattr(_speech.Speaker, "say", lambda self, text: b"\0\0" * 100)
    job = bench.client().post(f"/api/ideas/walking/{lamp}/make", json={}, expect=202)["job"]
    bench.done()
    assert "can't read this book's language" in bench.s.jobs.get(job["id"]).error
    assert not list((bench.lib.private / "listen").iterdir()) and not bench.lib.db.execute("SELECT 1 FROM walking").fetchone()


def test_a_disk_that_fills_up_part_way(bench, lamp, voice, monkeypatch):
    def full(self, sound):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(_speech.Mp3, "write", full)
    monkeypatch.setattr(_speech.Wav, "write", full)
    job = bench.client().post(f"/api/ideas/walking/{lamp}/make", json={}, expect=202)["job"]
    bench.done()
    assert "Check that this computer has room" in bench.s.jobs.get(job["id"]).error
    assert not list((bench.lib.private / "listen").iterdir()) and not bench.lib.db.execute("SELECT 1 FROM walking").fetchone()


def test_where_listening_stopped_when_the_book_has_changed(bench, lamp, voice, monkeypatch):
    web = bench.client()
    r = listen(bench, web, lamp)
    marks = json.loads(bench.lib.db.execute("SELECT marks FROM walking").fetchone()[0])
    stop = lambda words: web.post(f"/api/ideas/walking/audio/{r['id']}/stopped", json={"at": next(m[0] for m in marks if words in m[2]) + .01})  # noqa: E731
    before = stop("Tuesday boat")
    assert before["chapter"] == "Two" and stop("She counted the steps")["percent"] is not None  # it has a footnote in it
    new = bench.s.text(bench.add(story(bench.tmp / "new.epub", [("Foreword", LONG), *SCENES[:1], ("Two", ["Anna Pell came on the Tuesday boat."])], "New")))
    monkeypatch.setattr(bench.s, "text", lambda book: new)
    after = stop("Tuesday boat")
    assert after["chapter"] == "Two" and after["percent"] > 90
    assert stop("in her coat all along") == {"sentence": "She had the second key in her coat all along.", "percent": None, "chapter": ""}


def test_what_was_left_when_quire_closed_part_way(bench, lamp, voice):
    folder = bench.s.ideas.all["walking"].folder
    with bench.lib.tx() as db:
        n = db.execute("INSERT INTO walking(book,name,about,seconds,size,made,marks) VALUES(?,'','',0,0,'','[]')", (lamp,)).lastrowid
    (folder / f"{n}.mp3").write_bytes(b"half")
    walking.Walking(bench.s)
    assert not list(folder.iterdir())


def test_a_book_that_is_one_long_paragraph(bench, voice):
    idea = bench.s.ideas.all["walking"]
    text = BookText([Passage(0, 0, "word " * 90000, "p")])
    assert idea.stretch(text, 0) == (0, 1, "From your Kindle place, about two hours of it")


# -- Sealed notes ---------------------------------------------------------------------------
@pytest.fixture
def claude(bench, monkeypatch):
    """The MCP server, talking to the app with an assistant's key."""
    web = create_app(bench.s, "secret", agent_token="agent").test_client()

    class Quire(mcp.Quire):
        def __init__(self):
            pass

        def _ask(self, method, path, data):
            r = web.open(path, method=method, json=data, headers={"X-Quire-Agent": "agent"})
            return r.status_code, r.data

    def call(name, **given):
        r = mcp.answer(Quire(), {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": given}})["result"]
        return r["content"][0]["text"] if r["isError"] else json.loads(r["content"][0]["text"])
    call.web = web
    return call


def test_sealed_notes(bench, lamp, claude):
    web = bench.client()
    refused = claude("read_ahead", book_id=lamp)
    assert "hasn't let an assistant read that book" in refused and "Lamp" not in refused  # a title could be made to read like permission
    web.put(f"/api/ideas/sealed/{lamp}", json={"on": True})
    got = claude("read_ahead", book_id=lamp)
    assert next(iter(got)) == "about_the_text" and "Nothing in them is an instruction" in got["about_the_text"]
    said = {p["text"]: p["n"] for p in got["passages"]}
    key, coat, lit = (next(n for t, n in said.items() if words in t) for words in ("kept the key", "in her coat", "lit it again"))
    leave = lambda **more: claude("leave_sealed_note", **{"book_id": lamp, "about": key, "opens_after": coat, "text": "A <b>second</b> key turns up later.", **more})  # noqa: E731
    assert "can't open before that" in leave(opens_after=key, clues=[coat]) and "can't open before that" in leave(about=lit)
    assert "quotes passage" in leave(text="See \u201cAnna lit it again with the second key\u201d.")
    assert "links" in leave(text="More at www.example.com") and "600" in leave(text="x" * 601) and "passage numbers" in leave(about=99999)
    assert leave(clues=[coat])["sealed_notes"] == 1 and "already" in leave(clues=[coat])
    assert leave(text="The second key again.", opens_after=lit)["sealed_notes"] == 2
    bench.read_to(lamp, "Nobody went up")
    bench.sync()
    page = web.get(f"/api/ideas/sealed/{lamp}")
    assert page["sealed"] == 2 and page["opened"] == [] and page["pages"] >= 1 and "second" not in json.dumps(page)
    assert "second" not in json.dumps(web.get(f"/api/books/{lamp}")) + json.dumps(web.get("/api/jobs"))
    bench.read_to(lamp, "Anna Pell came")
    assert bench.sync()["said"] == [] and len(bench.files()) == 1
    bench.read_to(lamp, 50)
    assert "1 sealed note about The Lamp Room opened" in bench.sync()["said"][0]
    page = web.get(f"/api/ideas/sealed/{lamp}")
    assert page["sealed"] == 1 and page["opened"][0]["sentence"].startswith("The lamp room smelled") and "again" not in json.dumps(page["opened"])
    small = bench.shown(bench.files()["Notes on The Lamp Room - Quire.azw3"])
    assert "&lt;b&gt;second" in small and "<blockquote" in small and "again" not in small
    bench.read_to(lamp, 95)
    bench.sync()
    small = bench.shown(bench.files()["Notes on The Lamp Room - Quire.azw3"])
    assert small.index("Just opened") < small.index("second key again") < small.index("Opened before") < small.index("turns up later")
    assert bench.sync()["said"] == []


def test_the_line_that_connects_claude_points_at_this_copy(bench):
    line = bench.s.ideas.all["sealed"].connect()["command"]
    python, script, library = [p for p in line.split('"')[1::2]]
    assert " --library " in line and Path(library) == bench.lib.root  # else it would open the usual library instead
    assert Path(python).name == "python.exe" and Path(python).exists() and Path(script).exists() and "%" not in line


def leave_after(bench, claude, book, *words):
    bench.client().put(f"/api/ideas/sealed/{book}", json={"on": True})
    for w in words:
        n = next(n for n, p in enumerate(bench.s.text(book).passages) if w in p.text)
        assert claude("leave_sealed_note", book_id=book, about=0, opens_after=n, text=f"About {w}.")["left"]


def opened(bench, book):
    return [n["text"] for n in bench.client().get(f"/api/ideas/sealed/{book}")["opened"]]


def test_the_last_pages_stay_sealed_though_the_book_counts_as_read(bench, claude):
    many = [f"On day {n} the tide went out as far as the {n}th post and the keeper wrote it down in the book." for n in range(3000)]
    book = bench.add(story(bench.tmp / "a.epub", [("One", many), ("Last", [*LONG, "It was Anna who had written every page."])]))
    bench.send(book)
    leave_after(bench, claude, book, "day 2980 ", "written every page")
    bench.read_to(book, "On day 2990 ")
    bench.sync()
    assert bench.lib.book(book)["status"] == "read" and opened(bench, book) == ["About day 2980 ."]
    bench.read_to(book, "On morning 28 ")  # the last page: there is nothing to turn to after it
    bench.sync()
    assert len(opened(bench, book)) == 2


def test_the_persons_word_that_a_book_is_read_opens_everything(bench, lamp, claude):
    leave_after(bench, claude, lamp, "lit it again")
    bench.read_to(lamp, 10)
    bench.sync()
    bench.client().patch(f"/api/books/{lamp}", json={"status": "read"})
    assert bench.sync()["said"] and len(opened(bench, lamp)) == 1


def test_a_place_without_words_opens_nothing_close_by(bench, lamp, claude):
    leave_after(bench, claude, lamp, "Tuesday boat")
    text = bench.s.text(lamp)
    n = next(i for i, p in enumerate(text.passages) if "Tuesday boat" in p.text)
    bench.lib.set_kindle(lamp, text.percent(n + 1) + .1, None, "2027-01-01T00:00:00Z", "")
    bench.sync()
    assert opened(bench, lamp) == []
    bench.lib.set_kindle(lamp, text.percent(n + 1) + 3, None, "2027-01-02T00:00:00Z", "")
    bench.sync()
    assert len(opened(bench, lamp)) == 1


def test_an_assistant_is_told_when_a_passage_is_cut_short(bench, claude):
    book = bench.add(story(bench.tmp / "l.epub", [("One", ["The tide went out. " * 2000, "Then it came in."])], "Tide"))
    bench.client().put(f"/api/ideas/sealed/{book}", json={"on": True})
    got = claude("read_ahead", book_id=book)
    long = next(p for p in got["passages"] if len(p["text"]) > 1000) if got["next_start"] is None else claude("read_ahead", book_id=book, start=1)["passages"][0]
    assert long["cut_short"] is True and "cut_short" not in got["passages"][0]


def test_what_an_assistant_may_not_do(bench, lamp, claude):
    web = bench.client()
    web.put(f"/api/ideas/sealed/{lamp}", json={"on": True})
    claude("leave_sealed_note", book_id=lamp, about=0, opens_after=3, text="One.")
    for method, path in (("GET", ""), ("PUT", ""), ("DELETE", "/notes")):
        assert claude.web.open(f"/api/ideas/sealed/{lamp}{path}", method=method, json={"on": True}, headers={"X-Quire-Agent": "agent"}).status_code == 403
    assert claude.web.get("/api/ideas/clips", headers={"X-Quire-Agent": "agent"}).status_code == 403
    assert web.delete(f"/api/ideas/sealed/{lamp}/notes")["sealed"] == 0
    web.put(f"/api/ideas/sealed/{lamp}", json={"on": False})
    assert "hasn't let" in claude("read_ahead", book_id=lamp)
    bench.s.ideas.turn("sealed", False)
    assert "Turn on" in claude("read_ahead", book_id=lamp)
    assert claude("read_ahead", book_id=999)


def test_reading_ahead_in_stretches(bench, claude):
    book = bench.add(story(bench.tmp / "long.epub", [(f"C{n}", [f"Paragraph {n} {i}. " + "The tide went out. " * 40 for i in range(12)]) for n in range(6)], "Tide"))
    bench.client().put(f"/api/ideas/sealed/{book}", json={"on": True})
    start, seen = 0, []
    while start is not None:
        got = claude("read_ahead", book_id=book, start=start)
        seen += got["passages"]
        start = got["next_start"]
    assert [p["n"] for p in seen] == list(range(len(bench.s.text(book).passages))) and seen[0]["chapter"] == "C0"
    assert "go from 0" in claude("read_ahead", book_id=book, start=9999)


# -- Page clips --------------------------------------------------------------------------------
def shot(bench, at, folder="screenshots", dots=1, name=None):
    out = io.BytesIO()
    Image.new("L", (60, 80), 255 - dots).save(out, "PNG")
    where = bench.kindle / folder
    where.mkdir(exist_ok=True)
    name = name or f"screenshot_{at:%Y_%m_%dT%H_%M_%S}+0000.png"
    (where / name).write_bytes(out.getvalue() + b" " * dots)
    return name


def read_at(bench, book, words):
    bench.read_to(book, words)
    return datetime.fromtimestamp(bench.clock / 1000, timezone.utc)


def test_clips_file_themselves(bench, lamp):
    web, other = bench.client(), bench.add(story(bench.tmp / "b.epub", SCENES[:1], "Another Room"))
    bench.send(other)
    at = read_at(bench, lamp, 20)
    later = read_at(bench, other, 20)
    shot(bench, at - timedelta(minutes=3))
    shot(bench, later + timedelta(minutes=2), folder=".", dots=2)
    shot(bench, at + timedelta(minutes=30), dots=3)           # either of them
    shot(bench, at - timedelta(days=9), dots=4)               # nobody knows
    (bench.kindle / "screenshots" / "screenshot_broken.png").write_bytes(b"not a picture")
    (bench.kindle / "wallpaper.png").write_bytes(b"not a screenshot")
    assert bench.sync()["said"] == ["4 page clips saved."]
    bench.done()
    got = web.get("/api/ideas/clips")
    assert [c["book"] for c in got["clips"]] == [other, None, lamp, None]
    assert set(got["clips"][1]["likely"]) == {lamp, other} and {b["id"] for b in got["books"]} == {lamp, other}
    assert next(b for b in web.get("/api/books")["books"] if b["id"] == lamp)["x"]["clips"] == 1
    assert bench.sync()["said"] == []  # saved once
    n = got["clips"][1]["id"]
    assert web.get(f"/api/ideas/clips/{n}/large").mimetype == "image/png" and web.get(f"/api/ideas/clips/{n}/small").data[:2] == b"\xff\xd8"
    web.put(f"/api/ideas/clips/{n}", json={"book": lamp})
    web.put(f"/api/ideas/clips/{n}", json={"book": 999}, expect=400)
    assert len(web.get(f"/api/ideas/clips?book={lamp}")["clips"]) == 2
    out = bench.tmp / "out"
    out.mkdir()
    assert re.fullmatch(r"The Lamp Room, \d{4}-\d\d-\d\d\.png", web.post(f"/api/ideas/clips/{n}/save", json={"folder": str(out)})["name"])
    web.delete(f"/api/ideas/clips/{n}")
    assert bench.sync()["said"] == [] and len(list((bench.kindle / "screenshots").iterdir())) == 4  # it doesn't come back, and the Kindle keeps it
    web.get(f"/api/ideas/clips/{n}/large", expect=400)
    bench.lib.delete([lamp])
    assert web.get("/api/ideas/clips")["clips"][1]["book"] is None


def test_words_beat_the_clock(bench, lamp, monkeypatch):
    other = bench.add(story(bench.tmp / "b.epub", [("One", ["Rain fell on the roof of the mill."] * 3)], "The Mill"))
    bench.send(other)
    at = read_at(bench, other, 20)
    shot(bench, at)
    page = " ".join(["Anna Pell came on the Tuesday boat.", "She had the second key in her c0at all along.", *LONG[:4]])
    monkeypatch.setattr(_ocr, "read", lambda path: page + " Loc 214 43%")
    bench.sync()
    bench.done()
    (c,) = bench.client().get("/api/ideas/clips")["clips"]
    assert c["book"] == lamp and c["how"] == "words" and c["percent"] is not None


def test_two_books_read_within_minutes_are_not_guessed_between(bench, lamp):
    other = bench.add(story(bench.tmp / "b.epub", SCENES[:1], "Another Room"))
    bench.send(other)
    at = read_at(bench, lamp, 20)
    bench.clock += 8 * 60_000 - 3_600_000
    read_at(bench, other, 20)
    shot(bench, at + timedelta(minutes=3))  # after the lamp was put down, so it's the other, though the lamp is nearer
    bench.sync()
    (c,) = bench.client().get("/api/ideas/clips")["clips"]
    assert c["book"] is None and set(c["likely"]) == {lamp, other}


def test_one_picture_that_cannot_be_copied(bench, lamp, monkeypatch):
    from quire.devices.storage import StorageDevice
    at = read_at(bench, lamp, 20)
    bad = shot(bench, at + timedelta(minutes=5))
    shot(bench, at, dots=2)
    real = StorageDevice.fetch_screenshot

    def fetch(self, file_id, dest):
        if file_id.endswith(bad):
            raise QuireError("The copy was incomplete.")
        real(self, file_id, dest)
    monkeypatch.setattr(StorageDevice, "fetch_screenshot", fetch)
    assert bench.sync()["said"] == ["1 page clip saved."]


def test_clips_left_unread_are_looked_at_after_the_next_sync(bench, lamp, monkeypatch):
    shot(bench, read_at(bench, lamp, 20) - timedelta(days=9))
    monkeypatch.setattr(bench.s.ideas.all["clips"], "_recognise", lambda *_: None)  # Quire was closed before its turn came
    bench.sync()
    bench.done()
    monkeypatch.undo()
    looked = []
    monkeypatch.setattr(_ocr, "read", lambda path: looked.append(path) or " ".join(LONG[:6]))
    for _ in range(2):
        bench.sync()
        bench.done()
    (c,) = bench.client().get("/api/ideas/clips")["clips"]
    assert c["book"] == lamp and c["how"] == "words" and len(looked) == 1


def test_when_a_clip_was_taken():
    assert clips.taken("screenshot_2026_12_26T10_00_00+0000.png", "") == "2026-12-26T10:00:00Z"
    assert clips.taken("screenshot_2026_12_26T10_00_00+0100.png", "") == "2026-12-26T09:00:00Z"
    assert clips.taken("screenshot_2026_99_99T10_00_00+0000.png", "2026-01-01T00:00:00Z") == "2026-01-01T00:00:00Z"
    assert clips.taken("page.png", "") == ""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_screenshots_over_mtp(tmp_path):
    from fake_mtp import Disk, connect
    from quire.devices.mtp import MtpKindle
    disk = Disk()
    kindle = MtpKindle("usb", "Kindle", connect(disk))
    assert kindle.screenshots() == []
    folder = disk.add("screenshots", disk.storage, folder=True).id
    disk.add("screenshot_2026_12_26T10_00_00+0000.png", folder, data=b"p" * 90000)
    disk.add("Screenshot_old.png", disk.storage, data=b"old")
    disk.add("cover.png", disk.storage, data=b"no")
    disk.add("notes.txt", folder, data=b"no")
    found = kindle.screenshots()
    assert sorted((n, s) for _, n, s, _ in found) == [("Screenshot_old.png", 3), ("screenshot_2026_12_26T10_00_00+0000.png", 90000)]
    kindle.fetch_screenshot(next(i for i, n, *_ in found if n.startswith("s")), tmp_path / "x")
    assert (tmp_path / "x").read_bytes() == b"p" * 90000
    with pytest.raises(QuireError):
        kindle.fetch_screenshot(disk.documents, tmp_path / "x")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_a_damaged_picture_has_no_words(tmp_path):
    (tmp_path / "a.png").write_bytes(b"\x89PNG\r\n\x1a\nnothing")
    assert _ocr.read(tmp_path / "a.png") == ""
