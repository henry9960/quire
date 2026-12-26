"""Carry on walking: audio from the person's Kindle place to the end of the next chapter, made on this computer."""
from __future__ import annotations

import io
import json
import re
import shutil
import wave
from pathlib import Path

from flask import Response, request

from ..booktext import CJK, blocks, count_words
from ..epub import Epub, parse_html
from ..library import now
from ..service import free_name
from ..sidecar import letters
from ..util import QuireError, local, safe_name
from ..xhtml import clean
from . import Idea, _speech

KEEP = 5
LONGEST = 20_000   # words: about two hours, for books without chapters
ESSAY = 5_000      # words: half an hour, so the whole of it is read however many headings it has
PACE = 165         # words a minute at the usual speed, until a voice has been timed
SPEEDS = {-2: "Slower", 0: "Usual", 2: "A little faster", 4: "Faster"}
GONE = "\ue000"    # stands where a footnote mark was, so the stretches of text still count the same
MARK = re.compile(r"\s*[\[(]?(?:\d{1,4}|[*\u2020\u2021\u00a7]{1,4}|[a-z])[\])]?\s*")
SHORT = re.compile(r"(?:^|[\s(\u201c\u2018\"'])(?:Mr|Mrs|Ms|Dr|St|Prof|Capt|Col|Gen|Lt|Sgt|Rev|Hon|Messrs|Mme|Mlle|No|vs|cf|[A-Z])\.$")
SCRIPTS = {"ar": "\u0620-\u06d3", "he": "\u05d0-\u05ea", "ru": "\u0400-\u04ff", "el": "\u0370-\u03ff", "th": "\u0e00-\u0e7f", "hi": "\u0900-\u097f"}
SENTENCE = re.compile(r"(?<=[.!?\u2026\u061f\u06d4])[\"'\u201d\u2019)\]]*\s+|(?<=[\u3002\uff01\uff1f])[\u300d\u300f\uff09]*")


def sentences(text: str) -> list[str]:
    out, at = [], 0
    for m in SENTENCE.finditer(text):
        part = text[at:m.end()].strip()
        if part and not SHORT.search(part) and not text[m.end():m.end() + 1].islower():
            out.append(part)
            at = m.end()
    out.append(text[at:].strip())
    # A page-long sentence would leave Cancel waiting.
    return [piece.strip() for s in out for piece in re.findall(r"(?s).{1,600}(?:\s|$)|.{1,600}", s) if piece.strip()]


def _unmark(root) -> None:
    """Take the footnote marks out of a page."""
    for el in list(root.iter()):
        name = local(el).lower() if isinstance(el.tag, str) else ""
        if name not in ("a", "sup"):
            continue
        shown = "".join(el.itertext())
        if not MARK.fullmatch(shown):
            continue
        linked = "#" in el.get("href", "") or any("#" in a.get("href", "") for a in el.iter() if isinstance(a.tag, str))
        before = el.getprevious()
        before = (el.getparent().text if before is None else before.tail) if el.getparent() is not None else ""
        # Without a link, "10 to the 2" and "m2" are part of the sentence.
        if linked or (name == "sup" and re.search(r"(?:[^\W\d_]{3}|[.,;:!?'\"\u201d\u2019)\]])$", before or "")):
            for inner in el.iterdescendants():
                inner.text, inner.tail = "", ""
            el.text = GONE


class Walking(Idea):
    key, group = "walking", "While you read"
    label = "Carry on walking"
    what = "Turns the next stretch of a book into audio, from your Kindle place to the end of the next chapter, for a walk or the washing up."
    off = "Off: books are only for reading."
    default = True
    schema = ("CREATE TABLE IF NOT EXISTS walking(id INTEGER PRIMARY KEY AUTOINCREMENT, book INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE, "
              "name TEXT NOT NULL, about TEXT NOT NULL, seconds REAL NOT NULL, size INTEGER NOT NULL, made TEXT NOT NULL, "
              "marks TEXT NOT NULL, stopped REAL NOT NULL DEFAULT 0)")

    def __init__(self, service):
        super().__init__(service)
        with self.lib.tx() as db:
            left = db.execute("DELETE FROM walking WHERE name=''").rowcount  # Quire was closed while making it
        if left:
            self.tidy()

    @property
    def folder(self) -> Path:
        folder = self.lib.private / "listen"
        folder.mkdir(exist_ok=True)
        return folder

    def routes(self):
        return [("GET", "/<int:book>", self.view), ("POST", "/<int:book>/make", self.make), ("GET", "/audio/<int:n>", self.audio),
                ("POST", "/audio/<int:n>/stopped", self.stopped), ("POST", "/audio/<int:n>/save", self.save), ("DELETE", "/audio/<int:n>", self.delete),
                ("GET", "/setup", self.setup), ("PUT", "/setup", self.set_up), ("POST", "/sample", self.sample)]

    # -- voices -----------------------------------------------------------------------
    def chosen(self) -> dict:
        return {"voices": {}, "speed": 0, "pace": {}, **(self.lib.setting("walking") or {})}

    def voice(self, language: str) -> dict | None:
        """The voice for a language: the person's choice, else one from the same country, else the first."""
        short = language.split("-")[0].lower()
        fits = [v for v in _speech.voices() if v["language"].split("-")[0].lower() == short]
        own = self.chosen()["voices"].get(short)
        fits.sort(key=lambda v: (v["id"] != own, v["language"].lower() != language.lower()))
        return fits[0] if fits else None

    def language(self, book: dict, text) -> str:
        given = book["language"] or "und"
        if given.lower().split("-")[0] not in ("und", "en"):  # programs that make books often say English without looking
            return given
        some = "".join(p.text for p in text.passages[:300])[:20000]
        if len(CJK.findall(some)) * 4 < len(some):
            other = next((code for code, own in SCRIPTS.items() if len(re.findall(f"[{own}]", some)) * 4 > len(some)), None)
            return other or (given if given.lower() != "und" else "en")
        return "ja" if re.search(r"[\u3040-\u30ff]", some) else "ko" if re.search(r"[\uac00-\ud7af]", some) else "zh"

    def setup(self):
        mine, groups = self.chosen(), {}
        for v in _speech.voices():
            groups.setdefault(v["language"].split("-")[0].lower(), []).append(v)
        return {"speed": mine["speed"], "speeds": [[k, v] for k, v in SPEEDS.items()],
                "languages": [{"code": code, "name": _speech.language_name(code), "voices": [{**v, "country": v["language"][-2:]} for v in found],
                               "chosen": mine["voices"].get(code) or found[0]["id"]} for code, found in groups.items()]}

    def _choice(self) -> tuple[dict, int]:
        d = request.get_json(silent=True) or {}
        speed, known = d.get("speed"), {v["id"]: v for v in _speech.voices()}
        found = d.get("voices")
        if speed not in SPEEDS or not isinstance(found, dict) or not all(isinstance(i, str) and i in known for i in found.values()):
            raise QuireError("Choose a voice and a speed from the lists.")
        return found, speed

    def set_up(self):
        found, speed = self._choice()
        self.lib.set_setting("walking", {**self.chosen(), "voices": found, "speed": speed})
        return self.setup()

    def sample(self):
        found, speed = self._choice()
        if not found:
            raise QuireError("Choose a voice first.")
        sound = io.BytesIO()
        with wave.open(sound, "wb") as w, _speech.Speaker(next(iter(found.values())), speed, 24000) as speaker:
            w.setparams((1, 2, 24000, 0, "NONE", ""))
            w.writeframes(speaker.say("The rain had stopped by the time they reached the bridge."))
        return Response(sound.getvalue(), mimetype="audio/wav")

    # -- what to read -------------------------------------------------------------------
    def stretch(self, text, here: int | None) -> tuple[int, int, str] | None:
        """(first passage, the one after the last, what it covers in words), or None when there's nothing left to hear."""
        total, words = len(text.passages), text.words_before
        start = here if here is not None else text.chapters[0].start if text.chapters else 0
        ends, last = [], start
        for cut in [*dict.fromkeys(c.start for c in text.chapters if c.start > start), total]:
            if not ends or words[cut] - words[last] >= 60:  # a part's title page isn't a chapter
                ends.append(cut)
                last = cut
            if len(ends) == 2:
                break
        end = ends[-1] if len(ends) == 2 and words[total] > ESSAY else total
        whole = words[end] - words[start] <= LONGEST
        while words[end] - words[start] > LONGEST and end > start + 1:
            end -= 1
        if words[end] - words[start] < 20:
            return None
        chapter = text.chapter(end - 1)
        if words[end] - words[start] > LONGEST:  # the whole of it is one paragraph
            goes = ", about two hours of it"
        else:
            goes = (" to the end of the book" if end == total else ", about two hours of it" if not chapter
                    else f" to the end of {chapter.title}" if whole else f" to partway through {chapter.title}")
        return start, end, f"From {'your Kindle place' if here is not None else 'the beginning'}{goes}"

    def plan(self, book: int) -> dict:
        text = self.service.text(book)
        found, language = self.stretch(text, self.service.here(book)), self.language(self.lib.book(book), text)
        if not found:
            return {}
        voice, mine = self.voice(language), self.chosen()
        if voice is None:
            return {"missing": _speech.language_name(language)}
        start, end, about = found
        words = min(LONGEST, text.words_before[end] - text.words_before[start])
        minutes = words / (mine["pace"].get(voice["id"], PACE) * 3 ** (mine["speed"] / 10))
        return {"start": start, "end": end, "about": about, "words": words, "minutes": max(1, round(minutes)), "voice": voice}

    def view(self, book):
        self.lib.book(book)
        try:
            plan = self.plan(book)
        except QuireError:  # locked, or nothing to read in it
            plan = {}
        rows = self.lib.db.execute("SELECT id,about,seconds,size,made,stopped FROM walking WHERE book=? ORDER BY id DESC", (book,))
        return {"plan": plan and {k: plan[k] for k in ("about", "minutes", "missing") if k in plan},
                "recordings": [dict(r) for r in rows if self._path(r["id"], False)]}

    def _pieces(self, book: int, text, start: int, end: int):
        """(passage, sentence, seconds of quiet after it) for everything to say."""
        path, kind = self.service.readable(book)
        plain: dict[tuple, str] = {}
        if kind == "epub":
            with Epub(path) as epub:
                for part in {p.part for p in text.passages[start:end]}:
                    root = clean(parse_html(epub.read(text.parts[part])))
                    _unmark(root)
                    plain |= {(part, at): shown for at, (_, shown, _) in enumerate(blocks(root))}
        chapters = {c.start: c.title for c in text.chapters}
        for n in range(start, end):
            p = text.passages[n]
            near = letters("".join(x.text for x in text.passages[n:n + 4])).casefold()
            if n in chapters and letters(chapters[n]).casefold() not in near:  # its name is a picture, or missing
                yield n, chapters[n], 1.2
            said = [s for s in sentences(re.sub(rf"\s*{GONE}", "", plain.get((p.part, p.at), p.text))) if letters(s)]
            for i, s in enumerate(said):
                yield n, s, .3 if i < len(said) - 1 else 1.2 if p.kind[0] == "h" else .6

    # -- making it ------------------------------------------------------------------------
    def make(self, book):
        title, plan = self.lib.book(book)["title"], self.plan(book)
        if "missing" in plan:
            raise QuireError(f"Windows has no {plan['missing']} voice on this computer yet.")
        if not plan:
            raise QuireError("There's nothing left to read aloud in this book.")
        return self.service.jobs.start("ideas", "listen", f"Reading {title} aloud", 1, lambda job: self._record(job, book, title, plan))

    def _record(self, job, book, title, plan):
        text, speed, marks, sound, done, spoken = self.service.text(book), self.chosen()["speed"], [], 0, 0, 0
        job.step(plan["about"])
        if shutil.disk_usage(self.folder).free < 300_000_000:
            raise QuireError("There isn't enough room on this computer to make the audio.")
        with self.lib.tx() as db:
            n = db.execute("INSERT INTO walking(book,name,about,seconds,size,made,marks) VALUES(?,'',?,0,0,?,'[]')", (book, plan["about"], now())).lastrowid
        path, kept = None, False
        silent = lambda: spoken / 2 / writer.rate < done / 25  # noqa: E731 - a voice says nothing at all in a script it doesn't know
        try:
            writer, path = _speech.sound_file(self.folder / str(n))
            try:
                with _speech.Speaker(plan["voice"]["id"], speed, writer.rate) as speaker:
                    for passage, sentence, quiet in self._pieces(book, text, plan["start"], plan["end"]):
                        marks.append([round(sound / 2 / writer.rate, 2), passage, sentence])
                        said = speaker.say(sentence)
                        heard = said + bytes(int(quiet * writer.rate) * 2)
                        writer.write(heard)
                        sound += len(heard)
                        spoken += len(said)
                        done += count_words(sentence)
                        job.progress(min(.99, done / plan["words"]))
                        if done >= LONGEST or done >= 200 and silent():
                            break
                if silent():
                    raise QuireError(f"The voice {plan['voice']['name']} can't read this book's language. Check the language in the book's details.")
                kept = bool(marks)
            finally:
                writer.close(kept)
            if not kept:
                raise QuireError("There are no words to read aloud there.")
            seconds = sound / 2 / writer.rate
            with self.lib.tx() as db:
                if not db.execute("UPDATE walking SET name=?, seconds=?, size=?, marks=? WHERE id=?",
                                  (path.name, seconds, path.stat().st_size, json.dumps(marks), n)).rowcount:
                    raise QuireError("That book is no longer in the library.")
            if seconds > 60:
                mine, pace = self.chosen(), round(done / seconds * 60 / 3 ** (speed / 10))
                self.lib.set_setting("walking", {**mine, "pace": {**mine["pace"], plan["voice"]["id"]: pace}})
        except BaseException as e:
            kept = False
            if isinstance(e, OSError):
                raise QuireError(f"The audio couldn't be saved ({e.strerror or e}). Check that this computer has room for it.") from e
            raise
        finally:
            if not kept:
                with self.lib.tx() as db:
                    db.execute("DELETE FROM walking WHERE id=?", (n,))
            self.tidy()
        job.finish(title, True, book=book)

    def tidy(self) -> None:
        """Keep the last few recordings, and no file that belongs to none."""
        with self.lib.tx() as db:
            db.execute(f"DELETE FROM walking WHERE id NOT IN (SELECT id FROM walking ORDER BY id DESC LIMIT {KEEP})")
        ids = {str(r[0]) for r in self.lib.db.execute("SELECT id FROM walking")}
        for f in self.folder.iterdir():
            if f.stem not in ids:
                try:
                    f.unlink()
                except OSError:
                    pass  # being played: it goes next time

    # -- listening ----------------------------------------------------------------------------
    def _path(self, n: int, strict: bool = True) -> Path | None:
        row = self.lib.db.execute("SELECT name FROM walking WHERE id=?", (n,)).fetchone()
        path = self.folder / row[0] if row and row[0] else None
        if path and path.is_file():
            return path
        if strict:
            raise QuireError("That recording is gone. Quire keeps the last five.")
        return None

    def audio(self, n):
        path = self._path(n)
        return Response(path.read_bytes(), mimetype="audio/mpeg" if path.suffix == ".mp3" else "audio/wav")

    def stopped(self, n):
        """Remember where the listening stopped, and find the sentence that was being read."""
        self._path(n)
        at = (request.get_json(silent=True) or {}).get("at")
        if not isinstance(at, (int, float)) or not 0 <= at < 1e6:
            raise QuireError("The request wasn't understood.")
        with self.lib.tx() as db:
            db.execute("UPDATE walking SET stopped=? WHERE id=?", (at, n))
        row = self.lib.db.execute("SELECT * FROM walking WHERE id=?", (n,)).fetchone()
        marks = json.loads(row["marks"])
        _, passage, sentence = next((m for m in reversed(marks) if m[0] <= at), marks[0])
        try:
            text = self.service.text(row["book"])
            passage = self._find(text, passage, sentence)
        except QuireError:  # its file has gone
            passage = None
        if passage is None:
            return {"sentence": sentence, "percent": None, "chapter": ""}
        chapter = text.chapter(passage)
        return {"sentence": sentence, "percent": text.percent(passage), "chapter": chapter.title if chapter else ""}

    @staticmethod
    def _find(text, passage: int, sentence: str) -> int | None:
        """The passage a sentence is in now. The book's file may have been changed since the audio was made."""
        plain = lambda s: re.sub(r"\d", "", letters(s))  # noqa: E731 - the numbers of footnotes weren't read out
        if passage < len(text.passages) and (plain(sentence)[:20] in plain(text.passages[passage].text) or
                                             any(c.start == passage and c.title == sentence for c in text.chapters)):
            return passage
        spot = text.find(sentence)
        return spot.start if spot else None

    def save(self, n):
        path = self._path(n)
        dest = Path(str((request.get_json(silent=True) or {}).get("folder") or "").strip().strip('"')).expanduser()
        if not dest.is_absolute() or not dest.is_dir():
            raise QuireError("That folder doesn't exist. Paste its full path.")
        row = self.lib.db.execute("SELECT b.title, w.about FROM walking w JOIN books b ON b.id=w.book WHERE w.id=?", (n,)).fetchone()
        target = free_name(dest, f"{safe_name(row[0], 60)}, {safe_name(row[1][:1].lower() + row[1][1:], 60)}{path.suffix}")
        try:
            shutil.copyfile(path, target)
        except OSError as e:
            target.unlink(missing_ok=True)
            raise QuireError(f"It couldn't be saved there ({e.strerror or e}).") from e
        return {"name": target.name}

    def delete(self, n):
        with self.lib.tx() as db:
            db.execute("DELETE FROM walking WHERE id=?", (n,))
        self.tidy()
        return {"ok": True}
