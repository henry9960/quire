"""Who's this again? and The way back in."""
import re
from datetime import datetime, timedelta, timezone

import pytest
from bench import Bench, story

from quire.booktext import BookText, Chapter, Passage
from quire.ideas import wayback
from quire.ideas._names import Cast, sentences
from quire.mobi_read import MobiFile


def sea(tag, count=60):
    """Paragraphs of nothing much, about 24 words each, and no two alike."""
    return [f"The {tag} went on through night number {n}, and the light turned over the water "
            "while the rain came down on the slates and the gulls slept." for n in range(count)]


BOOK = [("The boat", ["Anna Pell came on the Tuesday boat with one bag.", "“Who are you?” Mr Ferris asked. He did not smile.",
                      "Anna was the new keeper’s daughter. She had never seen the lamp.", "Mr Ferris kept the key on a string.",
                      "Nobody told Tom Varley. Tom said he did not mind."]),
        ("The long winter", sea("storm")),
        ("The key", ["In the morning Anna found the stair.", "Mr Ferris laughed when he saw her there.",
                     "Boris Hale stood behind him. Boris said nothing.", *sea("gale")]),
        ("The fire", ["Anna Pell took the lantern from its hook, and Miss Pell was what they called her after that night.",
                      "Boris said he had set the fire himself."])]


@pytest.fixture
def bench(tmp_path):
    b = Bench(tmp_path)
    yield b
    b.close()


def book_of(*paras, chapters=()):
    return BookText([Passage(0, i, p, "p") for i, p in enumerate(paras)], [Chapter(t, n) for t, n in chapters])


def plain(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def small_text(bench, start):
    return plain(bench.shown(next(p for n, p in bench.files().items() if n.startswith(start))))


# -- names ------------------------------------------------------------------------------------------
def names(text, at=None):
    cast = Cast(text)
    found = cast.people(at or (len(text.passages), 0))
    return {frozenset(" ".join(filter(None, (f.title, *f.names))) for f in group) for group in found.values()}


def test_sentences():
    cut = lambda t: [t[a:b] for a, b in sentences(t)]  # noqa: E731
    assert cut("Mr. Ferris met J. Pell. “Who?” asked Anna. She left… Then it rained.") == ["Mr. Ferris met J. Pell.", "“Who?” asked Anna.",
            "She left…", "Then it rained."]
    assert cut("彼は来た。「誰？」と聞いた。") == ["彼は来た。", "「誰？」", "と聞いた。"]
    assert cut("") == [] and cut("no end") == ["no end"]


def test_who_is_named():
    text = book_of("Perhaps Anna laughed. Then Anna Pell said no, and Miss Anna Pell left for London on Monday.",
            "In London it rained. London was grey, and in London nobody spoke.",
                   "Mr Ferris asked her. Ferris shrugged.", "She asked Anna. The Castle stood in March.", "“Yes,” said Miss Pell.")
    assert names(text) == {frozenset({"Anna", "Anna Pell", "miss Anna Pell", "miss Pell"}), frozenset({"mr Ferris", "Ferris"})}


def test_two_people_are_never_taken_for_one():
    text = book_of("Anna Pell said no.", "Mr Pell laughed. Mrs Pell sighed. Pell nodded.", "Anna Karst said yes. Anna smiled.", "Anna Pell smiled.")
    found = names(text)
    assert frozenset({"mr Pell"}) in found and frozenset({"mrs Pell"}) in found and frozenset({"Anna Pell"}) in found
    assert not any("Anna" in g or "Pell" in g for g in found)   # could be either
    assert frozenset({"Anna Pell"}) in names(text, (1, 0))


def test_a_father_is_not_his_son():
    text = book_of("Tom Pell said he was ten. He kicked the ball.", "Tom Pell laughed and he ran.", "Tom Pell said he would go.",
                   "Mr Pell looked up from his desk. He was fifty.", "“Go,” said Mr Pell.")
    assert names(text) == {frozenset({"Tom Pell"}), frozenset({"mr Pell"})}


def test_what_comes_later_says_nothing_yet():
    text = book_of("The Baroness Orlo smiled at them.", "Vera said nothing.", "Vera Orlo laughed. “I am the Baroness Vera Orlo,” said Vera.")
    assert frozenset({"Vera"}) in names(text, (2, 0)) and not any(len(g) > 1 for g in names(text, (2, 0)))
    assert any({"Vera", "Vera Orlo", "baroness Orlo"} <= g for g in names(text))


def test_no_capitals_no_names():
    assert not Cast(book_of("彼は来た。先生は笑った。", "그는 웃었다.")).mentions and not Cast(BookText([])).mentions
    russian = Cast(book_of("«Нет», — сказал Иван.", "Потом Иван спросил Анну.", "Но Иван ответил сразу.", "Нет, Иван, не надо."))
    assert {m.form.names for m in russian.mentions} == {("Иван",), ("Анну",)}


# -- who's this again ----------------------------------------------------------------------------------
def test_a_name_that_comes_back(bench):
    bench.turn("whois", True)
    book = bench.add(story(bench.tmp / "a.epub", BOOK))
    bench.send(book)
    shown = bench.shown(bench.file_of(book))
    marks = re.findall(r'<a [^>]*class="quire-whois"[^>]*>([^<]*)</a>', shown)
    assert marks == ["Anna", "Mr Ferris", "Anna Pell", "Boris"]
    notes = [plain(n) for n in shown.split('class="quire-note"')[1:]]
    assert "From “The boat”: Anna Pell came on the Tuesday boat with one bag. Anna was the new keeper’s daughter." in notes[0]
    assert "Mr Ferris asked. He did not smile." in notes[1] and "The boat" in notes[1]
    assert "Boris Hale stood behind him." in notes[3] and "fire" not in "".join(notes)
    for name in ("Anna", "Mr Ferris"):  # the mark and its note lead to each other
        assert len(re.findall(rf'<a [^>]*href="kindle:pos:fid:[^"]+"[^>]*>{name}</a>', shown)) >= 2
    f = MobiFile(bench.file_of(book))
    assert "text-decoration: none" in f.raw_text(f.main).decode("utf-8", "ignore")
    contents = bench.shown(bench.file_of(book)).count("Notes on names")
    assert contents == 1 or contents == 2  # its own heading and title, never a person's name


def test_links_lead_to_the_right_note(bench):
    from quire.dressing import Dressing
    path = story(bench.tmp / "a.epub", BOOK)
    book = bench.add(path)
    d = Dressing(path)
    bench.s.ideas.all["whois"].dress(bench.lib.book(book), bench.s.text(book), d)
    out = bench.tmp / "out.epub"
    d.save(out)
    d.close()
    import zipfile
    with zipfile.ZipFile(out) as z:
        text, notes = z.read("OEBPS/ch2.xhtml").decode(), z.read("OEBPS/quire-whois.xhtml").decode()
    ident, href = re.search(r'<a id="([^"]+)"[^>]*href="([^"]+)"[^>]*>Anna</a>', text).groups()
    assert href == "quire-whois.xhtml#n1" and f'<p id="n1"><a href="ch2.xhtml#{ident}">Anna</a>' in notes
    assert d.toc[-1].title == "Notes on names" and len(d.toc) == 5


def test_the_end_of_the_book_is_still_the_end(bench):
    bench.turn("whois", True)
    book = bench.add(story(bench.tmp / "a.epub", BOOK))
    bench.send(book)
    bench.read_to(book, "Boris</a> said he had set")
    bench.sync()
    assert bench.lib.kindle(book)["percent"] > 98 and bench.lib.book(book)["status"] == "read"


def test_the_book_s_own_notes_get_no_links(bench):
    """A note at the back is opened from the first chapter, where "what comes before" it hasn't been read."""
    bench.turn("whois", True)
    notes = ["<p id='n1'><a href='#n2'>1.</a> Boris is a common name there.</p>", "<p id='n2'>Boris is short. <a href='ch0.xhtml#r1'>Back</a></p>",
             "<ul><li id='n3'><p>Boris again.</p><p><a href='ch0.xhtml#r1'>Back</a></p></li></ul>"]
    book = bench.add(story(bench.tmp / "a.epub", [("One", ["<p id='r1'>It rained.<a href='ch3.xhtml#n1'>1</a></p>"]),
                                                  ("Two", ["Boris Hale came. Boris said he was the killer.", "Boris laughed."]), ("Three", sea("fog")),
                                                  ("Remarks", notes)]))
    bench.send(book)
    assert "quire-whois" not in bench.shown(bench.file_of(book))


def test_names_that_cannot_carry_a_link(bench):
    bench.turn("whois", True)
    chapters = [BOOK[0], BOOK[1], ("Back", ["<p><a href='ch0.xhtml'>Anna</a> found the stair.</p>", "<p>Then <i>An</i>na slept.</p>",
            "<div>So <b>Anna</b> said.<p>Rain.</p>It stopped.</div>",
                                            "<p>It was <b>Anna</b> who woke.</p>"])]
    book = bench.add(story(bench.tmp / "a.epub", chapters))
    bench.send(book)
    shown = bench.shown(bench.file_of(book))
    assert len(re.findall('class="quire-whois"', shown)) == 1 and re.search(r'It was <b[^>]*><a [^>]*>Anna</a></b> who woke', shown)


@pytest.mark.parametrize("chapters", [[("一", ["彼は来た。"] * 30)], [("", ["Anna Pell said no."])], BOOK[:1]])
def test_books_with_nothing_to_note_go_as_they_are(bench, chapters):
    bench.turn("whois", True)
    book = bench.add(story(bench.tmp / "a.epub", chapters))
    bench.send(book)
    assert "quire-" not in bench.shown(bench.file_of(book))


# -- the way back in ----------------------------------------------------------------------------------------
@pytest.fixture
def away(bench, monkeypatch):
    """A book left at the key, with the days since then to choose."""
    bench.turn("wayback", True)
    bench.lib.set_setting("wayback_auto", True)
    book = bench.add(story(bench.tmp / "a.epub", BOOK))
    bench.send(book)
    bench.read_to(book, "Mr Ferris laughed when he saw")
    at = datetime.fromtimestamp(bench.clock / 1000, timezone.utc)
    bench.later = lambda days: monkeypatch.setattr(wayback, "today", lambda: at + timedelta(days=days))
    bench.later(1)
    return book


def test_nothing_goes_onto_a_kindle_unasked(bench, away):
    bench.lib.set_setting("wayback_auto", None)
    bench.later(15)
    assert not bench.sync()["said"] and not any(n.startswith("The way") for n in bench.files())
    web = bench.client()
    assert web.get("/api/ideas/wayback/setup") == {"days": 14, "auto": False}
    web.put("/api/ideas/wayback/setup", json={"days": 14, "auto": True})
    assert bench.sync()["said"] == ["The way back into The Lamp Room is on the way to your Kindle."]


def test_a_way_back(bench, away):
    bench.mark("The Lamp Room", "Ada Quill", "Mr Ferris kept the key on a string.", note="remember this")
    bench.mark("The Lamp Room", "Ada Quill", "Boris said he had set the fire himself.")
    bench.sync()
    assert not any(n.startswith("The way") for n in bench.files())
    bench.later(15)
    assert bench.sync()["said"] == ["The way back into The Lamp Room is on the way to your Kindle."]
    text = small_text(bench, "The way back into")
    assert "In the morning Anna found the stair. Your page starts here." in text and "laughed when he saw" not in text
    assert "Your note: remember this" in text and "Boris" not in text and "fire" not in text and "lantern" not in text
    met = text[text.index("People you’ve met"):]
    assert "Anna was the new keeper’s daughter." in met and "Mr Ferris asked." in met and "Tom" not in met
    made = bench.s.small.of("wayback")[0].id
    bench.sync()
    assert bench.s.small.of("wayback")[0].id == made    # once for each pause
    bench.read_to(book := away, "Boris Hale stood")
    bench.later(2)
    bench.sync()
    assert not any(n.startswith("The way") for n in bench.files())
    bench.later(40)
    bench.sync()
    assert any(n.startswith("The way") for n in bench.files()) and bench.lib.book(book)["status"] == "reading"


def test_the_button_and_the_days(bench, away):
    web = bench.client()
    other = bench.add(story(bench.tmp / "b.epub", BOOK[:1], title="Unread"))
    assert "doesn't know your place" in web.post(f"/api/ideas/wayback/{other}", json={}, expect=400)["error"]
    bench.sync()
    assert web.post(f"/api/ideas/wayback/{away}", json={}, expect=202)["job"]
    bench.done()
    assert any(n.startswith("The way") for n in bench.files())
    assert web.get("/api/ideas/wayback/setup") == {"days": 14, "auto": True}
    assert web.put("/api/ideas/wayback/setup", json={"days": 3, "auto": True}) == {"days": 3, "auto": True}
    for bad in (0, 1000, "soon", None):
        web.put("/api/ideas/wayback/setup", json={"days": bad}, expect=400)


def test_only_a_few_at_once(bench, away):
    books = [away]
    for i in range(5):
        books.append(bench.add(story(bench.tmp / f"{i}.epub", [(BOOK[0][0], [f"Book {i} begins here.", *BOOK[0][1]]), *BOOK[1:]], title=f"Lamp {i}")))
        bench.send(books[-1])
        bench.read_to(books[-1], 60)
    bench.sync()
    bench.lib.update(books[-1], {"status": "read"})
    bench.later(30)
    bench.sync()
    assert len(bench.s.small.of("wayback")) == 3 and not any(s.data["book"] == books[-1] for s in bench.s.small.of("wayback"))
    bench.sync()
    assert len(bench.s.small.of("wayback")) == 3
    bench.lib.delete([bench.s.small.of("wayback")[0].data["book"]])
    bench.sync()
    assert len(bench.s.small.of("wayback")) == 2


def test_a_way_back_without_chapters_or_capitals(bench, monkeypatch):
    bench.turn("wayback", True)
    bench.lib.set_setting("wayback_auto", True)
    book = bench.add(story(bench.tmp / "a.epub", [("一", ["".join(f"{n}番目の夜の{k}時にも灯は回り続けた。" for k in range(40)) for n in range(9)])], title="灯台",
            author="Mori", language="ja"))
    bench.send(book)
    bench.read_to(book, "5番目の夜")
    bench.sync()
    web = bench.client()
    web.post(f"/api/ideas/wayback/{book}", json={}, expect=202)
    bench.done()
    text = small_text(bench, "The way back into")
    assert "4番目の夜" in text and "5番目" not in text and len(text) < 1500
