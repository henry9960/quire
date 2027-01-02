import os
import sqlite3
import sys
import zipfile
from pathlib import Path

import pytest
from helpers import epub, png, spoil

from quire import clippings, convert, formats
from quire.epub import Epub, write_metadata
from quire.library import Library
from quire.meta import Meta
from quire.mobi_read import MobiFile, faulty
from quire.service import Service
from quire.util import QuireError, author_sort, match_key, safe_name, split_authors


@pytest.fixture
def lib(tmp_path):
    library = Library(tmp_path / "lib")
    yield library
    library.close()


@pytest.fixture
def service(lib):
    s = Service(lib)
    yield s
    s.close()


def wait(job):
    import time
    for _ in range(600):
        if job.state not in ("waiting", "running"):
            return job.view()
        time.sleep(0.05)
    raise AssertionError("job never finished")


def test_import_edit_delete_restore(lib, tmp_path):
    src = epub(tmp_path / "a.epub")
    assert lib.add_file(src)["result"] == "added"
    assert lib.add_file(src)["result"] == "duplicate"
    b = lib.search("unicode")["books"][0]
    assert (b["title"], b["authors"], b["cover"]) == ("The Test Book", ["Zoë Ünïcode"], True)
    assert b["title_sort"] == "Test Book, The"
    b = lib.update(b["id"], {"title": 'What? "Now": A/B', "authors": ["Ann Lee"], "tags": ["x", "X", "y"], "rating": 4})
    path = lib.file(b["id"], "epub")
    assert path.is_file() and path.parent.parent.name == "Ann Lee" and b["tags"] == ["x", "y"]
    assert not (lib.root / "Zoë Ünïcode").exists()
    lib.set_position(b["id"], 2, 0.5, 40)
    lib.set_notes(b["id"], "Lent to Zoë.\nChapter 3!")
    tokens = lib.delete([b["id"]])["tokens"]
    assert lib.search()["total"] == 0 and not path.exists()
    (new,) = lib.restore(tokens)["ids"]
    got = lib.book(new)
    assert got["uuid"] == b["uuid"] and got["rating"] == 4 and lib.position(new)["spine"] == 2
    assert lib.notes(new)["text"] == "Lent to Zoë.\nChapter 3!"
    assert lib.file(new, "epub").read_bytes() == src.read_bytes() and lib.cover_path(new).is_file()


def test_notes(lib, tmp_path):
    i, other = (lib.add_file(epub(tmp_path / f"{t}.epub", title=t))["book"] for t in ("One", "Two"))
    before = lib.book(i)["modified"]
    assert lib.notes(i) == {"text": "", "updated": ""}
    assert lib.set_notes(i, " <b>half</b> 'way'\n")["text"] == " <b>half</b> 'way'\n" and not lib.notes(other)["text"]
    assert lib.set_notes(i, "again")["updated"] and lib.notes(i)["text"] == "again"
    assert lib.book(i)["modified"] == before  # the cover and the copy on the Kindle are as they were
    lib.set_notes(i, "  \n")
    assert lib.notes(i) == {"text": "", "updated": ""}
    for book, text in ((i, None), (i, "x" * 200_001), (999, "x")):
        with pytest.raises(QuireError):
            lib.set_notes(book, text)


@pytest.mark.parametrize("query,hits", [
    ("", 2), ("test", 1), ("zoe", 1), ('author:"Zoë Ünïcode"', 1), ("tag:classics", 2), ("-tag:classics", 0), ("format:epub", 2),
    ("status:unread", 2), ("rating:>=1", 0), ("year:<1900", 2), ("%", 0), ("_", 0), ("'; DROP TABLE books;--", 0), ('"', 0), ("tag:", 0),
    ("nofield:x", 0), ('author:"a""b"', 0)])
def test_search(lib, tmp_path, query, hits):
    lib.add_file(epub(tmp_path / "a.epub"))
    lib.add_file(epub(tmp_path / "b.epub", title="Another", author="Bo Li"))
    assert lib.search(query)["total"] == hits


def test_same_book_new_format_joins(lib, tmp_path, service):
    src = epub(tmp_path / "a.epub")
    i = lib.add_file(src)["book"]
    made = service.produce(i, "azw3")
    assert lib.add_file(made, "x.azw3") == {"result": "format", "book": i, "title": "The Test Book", "format": "azw3"}
    lib.remove_format(i, "azw3")
    with pytest.raises(QuireError):
        lib.remove_format(i, "epub")


def test_edits_reach_the_kindle_file(service, lib, tmp_path):
    i = lib.add_file(epub(tmp_path / "a.epub"))["book"]
    lib.update(i, {"title": "Renamed", "authors": ["New Name"], "series": "S", "series_index": "2"})
    path, fmt, _ = service.best_for(i, "kindle")
    assert fmt == "azw3" and MobiFile(path).metadata().title == "Renamed"
    path, fmt = service.for_amazon(i)
    with Epub(path) as b:
        m = b.metadata()
    assert (m.title, m.authors, m.series, m.series_index) == ("Renamed", ["New Name"], "S", 2.0)


def test_a_faulty_azw3_is_made_again(service, lib, tmp_path):
    """The only copy of a book may be one that came back from a Kindle, from when Quire got them wrong."""
    good = service.produce(lib.add_file(epub(tmp_path / "a.epub", paragraphs=150))["book"], "azw3")
    (tmp_path / "old.azw3").write_bytes(spoil(good.read_bytes()))
    i = Library(tmp_path / "two")
    s = Service(i)
    try:
        book = i.add_file(tmp_path / "old.azw3")["book"]
        assert faulty(i.file(book, "azw3"))
        path, fmt, _ = s.best_for(book, "kindle")
        assert fmt == "azw3" and not faulty(path)
        from quire.epub import parse_html
        from quire.util import text_of
        text = lambda p: [" ".join(text_of(parse_html(d).find("{*}body")).split()) for _, d in MobiFile(p).contents().pages]  # noqa: E731
        assert text(path) == text(good)
    finally:
        s.close()


def test_send_and_fetch_jobs(service, lib, tmp_path):
    kindle = tmp_path / "k"
    (kindle / "documents").mkdir(parents=True)
    (kindle / "system" / "thumbnails").mkdir(parents=True)
    (kindle / "documents" / "Other - Jo Bloggs.txt").write_text("hello")
    i = lib.add_file(epub(tmp_path / "a.epub"))["book"]
    lib.set_setting("folders", [str(kindle)])
    service.devices.rescan()
    (d,) = [d for d in service.devices.list() if d["connection"] == "folder"]
    view = wait(service.send(d["id"], [i]))
    assert view["state"] == "done" and view["ok"] == 1, view
    assert list((kindle / "system" / "thumbnails").glob("thumbnail_*_EBOK_portrait.jpg"))
    books = service.device_books(d["id"])
    assert {b["title"]: b["book"] for b in books} == {"The Test Book - Zoë Ünïcode": i, "Other - Jo Bloggs": None}
    view = wait(service.import_from_device(d["id"], [{"id": b["id"], "name": b["name"]} for b in books]))
    assert sorted(r["result"] for r in view["results"]) == ["added", "format"]
    view = wait(service.delete_from_device(d["id"], [{"id": "../a.epub", "name": "x"}]))
    assert view["failed"] == 1 and (tmp_path / "a.epub").exists()


def test_calibre_import(service, lib, tmp_path):
    root = tmp_path / "Calibre"
    (root / "A" / "B (1)").mkdir(parents=True)
    epub(root / "A" / "B (1)" / "B - A.epub")
    (root / "A" / "B (1)" / "cover.jpg").write_bytes(png("green", (200, 300), "JPEG"))
    db = sqlite3.connect(root / "metadata.db")
    db.executescript("""
      CREATE TABLE books(id,title,sort,author_sort,timestamp,pubdate,series_index,path,uuid,has_cover);
      INSERT INTO books VALUES(1,'Calibre Title','Calibre Title','B, A','2020-01-02 03:04:05+00:00','1999-05-06',3,'A/B (1)','u-1',1);
      CREATE TABLE authors(id,name); INSERT INTO authors VALUES(1,'Last| First'); CREATE TABLE books_authors_link(id,book,author); INSERT INTO books_authors_link VALUES(1,1,1);
      CREATE TABLE tags(id,name); INSERT INTO tags VALUES(1,'T'); CREATE TABLE books_tags_link(id,book,tag); INSERT INTO books_tags_link VALUES(1,1,1);
      CREATE TABLE series(id,name); INSERT INTO series VALUES(1,'Ser'); CREATE TABLE books_series_link(id,book,series); INSERT INTO books_series_link VALUES(1,1,1);
      CREATE TABLE publishers(id,name); CREATE TABLE books_publishers_link(id,book,publisher);
      CREATE TABLE ratings(id,rating); INSERT INTO ratings VALUES(1,8); CREATE TABLE books_ratings_link(id,book,rating); INSERT INTO books_ratings_link VALUES(1,1,1);
      CREATE TABLE languages(id,lang_code); CREATE TABLE books_languages_link(id,book,lang_code);
      CREATE TABLE comments(id,book,text); INSERT INTO comments VALUES(1,1,'<p>Hi</p>'); CREATE TABLE identifiers(id,book,type,val);
      CREATE TABLE data(id,book,format,uncompressed_size,name); INSERT INTO data VALUES(1,1,'EPUB',1,'B - A');""")
    db.commit()
    db.close()
    view = wait(service.import_path(str(root)))
    assert view["ok"] == 1, view
    b = lib.book(view["results"][0]["book"])
    assert (b["title"], b["authors"], b["series"], b["series_index"], b["rating"], b["tags"]) == \
        ("Calibre Title", ["Last, First"], "Ser", 3.0, 4, ["T"])
    assert b["added"].startswith("2020-01-02") and b["cover"]


def test_metadata_writing_keeps_the_book(tmp_path):
    src = epub(tmp_path / "a.epub")
    with Epub(src) as b:
        m = b.metadata()
    m.title, m.cover = "New & <Improved>", png("green", (400, 600), "JPEG")
    write_metadata(src, tmp_path / "b.epub", m)
    with Epub(tmp_path / "b.epub") as b, Epub(src) as a:
        assert b.metadata().title == "New & <Improved>" and b.cover_item().type == "image/png"
        assert [i.href for i in a.spine] == [i.href for i in b.spine]
        assert a.read(a.spine[0].href) == b.read(b.spine[0].href)
    assert zipfile.ZipFile(tmp_path / "b.epub").infolist()[0].filename == "mimetype"


@pytest.mark.parametrize("name,data,want", [
    ("a.txt", "Intro line.\n\nChapter 1\n\nHello there\nwrapped line.\n\nChapter 2\n\nBye.".encode("utf-16"), ["Hello there wrapped line.", "Bye."]),
    ("a.html", b"<title>T</title><h1>One</h1><p>Hi<script>bad()</script><h1>Two</h1><p>Yo <b>bold", ["Hi", "Yo bold"]),
    ("a.fb2", '<?xml version="1.0"?><FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0"><description><title-info><book-title>F</book-title>'
              '<author><first-name>A</first-name><last-name>B</last-name></author></title-info></description><body><section><title><p>C1</p></title>'
              '<p>Text <emphasis>x</emphasis></p></section></body></FictionBook>'.encode(), ["Text x"]),
])
def test_other_formats_become_epub_and_azw3(tmp_path, name, data, want):
    p = tmp_path / name
    p.write_bytes(data)
    fmt = formats.detect(p)
    m = formats.read(p)
    convert.convert(p, fmt, tmp_path / "o.epub", "epub", m)
    convert.convert(p, fmt, tmp_path / "o.azw3", "azw3", m)
    with Epub(tmp_path / "o.epub") as b:
        text = " ".join(b.read(i.href).decode() for i in b.spine)
        assert b.toc()
    from quire.epub import parse_html
    from quire.util import text_of
    flat = " ".join(text_of(parse_html(d)) for _, d in MobiFile(tmp_path / "o.azw3").contents().pages)
    for w in want:
        assert w in flat
    assert "bad()" not in text


def test_azw3_back_to_epub(service, lib, tmp_path):
    i = lib.add_file(epub(tmp_path / "a.epub"))["book"]
    made = service.produce(i, "azw3")
    convert.convert(made, "azw3", tmp_path / "back.epub", "epub", Meta(title="B", authors=["C"]))
    with Epub(tmp_path / "back.epub") as b:
        assert len(b.spine) == 5 and len(b.toc()) >= 5 and any(x.type == "image/jpeg" for x in b.items.values())


CLIPS = ("\ufeffA Book (Subtitle) (Last, First)\r\n- Your Highlight on page 21 | Location 317-319 | Added on Friday, 1 May 2020 10:00:00\r\n\r\nTwo\nlines\r\n==========\r\n"
         "\ufeffA Book (Subtitle) (Last, First)\r\n- Your Note on Location 319 | Added on Friday, 1 May 2020 10:00:00\r\n\r\nmy note\r\n==========\r\n"
         "Buch\r\n- Ihre Markierung auf Seite 5 | Position 60-61 | Hinzugefügt am Freitag\r\n\r\nText\r\n==========\r\n"
         "本\r\n- 您在位置 #123-124的标注 | 添加于 2020年\r\n\r\n文字\r\n==========\r\n")


def test_clippings(lib):
    items = clippings.parse(CLIPS.encode("utf-8"))
    assert [(c.title, c.author, c.kind, c.page, c.location) for c in items] == [
        ("A Book (Subtitle)", "Last, First", "highlight", "21", "317-319"), ("A Book (Subtitle)", "Last, First", "note", "", "319"),
        ("Buch", "", "highlight", "5", "60-61"), ("本", "", "highlight", "", "123-124")]
    assert items[0].text == "Two\nlines"
    assert lib.add_clippings(items) == 4 and lib.add_clippings(items) == 0
    assert "> Two\n> lines\n\n**Note:** my note\n" in clippings.to_markdown(lib.clippings())
    # A note is a row of its own, as on the Kindle, that says which highlight it belongs to.
    rows = clippings.joined(lib.clippings())
    mark, note = next(c for c in rows if c["text"] == "Two\nlines"), next(c for c in rows if c["kind"] == "note")
    assert mark["notes"] == [{"id": note["id"], "text": "my note"}] and note["on"] == mark["id"] and mark["on"] is None and len(rows) == 4


def test_notes_at_the_same_place_stay_with_their_own_words():
    def c(i, kind, text, key, made=""):
        return {"id": i, "book": 1, "title": "T", "author": "A", "kind": kind, "page": "", "location": "~0", "text": text, "key": key, "made": made}
    here = [c(1, "highlight", "one", "quire:a"), c(2, "highlight", "two", "quire:b"), c(3, "note", "on two", "quire:b:note"), c(4, "note", "on one", "quire:a:note")]
    kobo = [c(1, "highlight", "one", "k1", "t1"), c(2, "note", "on one", "k2", "t1"), c(3, "highlight", "two", "k3", "t2"), c(4, "note", "on two", "k4", "t2")]
    for rows in (here, kobo, [{**r, "location": "~4"} for r in here], [{**r, "location": "~4"} for r in kobo]):
        got = {r["text"]: [n["text"] for n in r["notes"]] for r in clippings.joined(rows) if r["kind"] == "highlight"}
        assert got["one"] == ["on one"] and got["two"] == ["on two"], rows


@pytest.mark.parametrize("junk", [b"", b"x", b"PK\x03\x04junk", b"%PDF-1.4 junk", b"\0" * 60 + b"BOOKMOBI" + b"\xff" * 200, b"\0" * 60 + b"BOOKMOBI" + b"\0" * 20])
@pytest.mark.parametrize("ext", ["epub", "mobi", "pdf", "txt"])
def test_damaged_files_are_refused_politely(lib, tmp_path, junk, ext):
    p = tmp_path / f"a.{ext}"
    p.write_bytes(junk)
    try:
        lib.add_file(p)
    except QuireError:
        pass


def test_names():
    assert safe_name("CON") == "_CON" and safe_name("a/b:c?. ") == "a_b_c_" and safe_name("  ") == "Untitled"
    assert author_sort("Ludwig van Beethoven") == "van Beethoven, Ludwig" and author_sort("Martin Luther King Jr.") == "King, Martin Luther Jr."
    assert split_authors("Le Guin, Ursula K.") == ["Ursula K. Le Guin"]
    assert split_authors("Neil Gaiman & Terry Pratchett; A B") == ["Neil Gaiman", "Terry Pratchett", "A B"]
    assert split_authors("Neil Gaiman, Terry Pratchett") == ["Neil Gaiman", "Terry Pratchett"]


def html_book(path, title, author, extra=""):
    path.write_text(f"<html><head><title>{title}</title><meta name='author' content='{author}'></head><body><p>{title} {extra}</p></body></html>", encoding="utf-8")
    return path


def test_different_books_are_never_joined(lib, tmp_path):
    lib.add_file(epub(tmp_path / "a.epub", title="C: The Complete Reference", author="Herbert Schildt"))
    assert lib.add_file(html_book(tmp_path / "b.html", "C++: The Complete Reference", "Herbert Schildt"))["result"] == "added"
    i = lib.add_file(epub(tmp_path / "c.epub", title="One Piece", author="E Oda"))["book"]
    lib.update(i, {"series": "One Piece", "series_index": 1})
    m = Meta(title="One Piece", authors=["E Oda"], series="One Piece", series_index=2.0)
    assert lib._same_book(m, "cbz") == (None, i)
    m.series_index = 1.0
    assert lib._same_book(m, "cbz") == (i, None) and lib._same_book(m, "epub") == (None, i)
    for a, b in (("काल", "कील"), ("ガス", "カス"), ("!!!", "???"), ("C", "C#")):
        assert match_key(a) != match_key(b)
    assert match_key("Don’t Look: Now") == match_key("don't look_ now")


def test_a_namesake_on_the_device_is_not_ours(lib, tmp_path):
    i = lib.add_file(epub(tmp_path / "a.epub", title="The Complete Stories", author="Flannery O'Connor"))["book"]
    assert lib.match_book("The Complete Stories", ["Franz Kafka"]) == (None, False)
    assert lib.match_book("The Complete Stories", ["O'Connor, Flannery"]) == (i, True)
    assert lib.match_book("The Complete Stories", []) == (i, False)
    lib._create(lib.meta(i))  # another translation
    assert lib.match_book("The Complete Stories", ["O'Connor, Flannery"]) == (None, False)


def test_undo_in_awkward_orders(lib, tmp_path, monkeypatch):
    src = epub(tmp_path / "a.epub")
    i = lib.add_file(src)["book"]
    j = lib.add_file(epub(tmp_path / "b.epub", title="B"))["book"]
    kept, rename = lib.folder(j), os.rename

    def refuse(src, dst):
        if Path(src) == kept:
            raise PermissionError(13, "Permission denied")
        rename(src, dst)
    if sys.platform != "win32":  # other systems let an open file go, so only a folder that can't be changed is refused
        monkeypatch.setattr(os, "rename", refuse)
    with open(lib.file(j, "epub"), "rb"):
        r = lib.delete([i, j, 999])
    assert len(r["tokens"]) == 1 and len(r["errors"]) == 2 and lib.search()["total"] == 1
    assert [t["title"] for t in lib.trash_list()] == ["The Test Book"]
    uuid = __import__("json").loads((lib.trash / r["tokens"][0] / "book.json").read_text())["uuid"]
    lib.create(Meta(title="Same", authors=["X"]), [], uid=uuid)
    back = lib.restore(["1-1", *r["tokens"]])
    assert len(back["ids"]) == 1 and len(back["errors"]) == 1 and lib.file(back["ids"][0], "epub").is_file()
    assert lib.restore(r["tokens"])["ids"] == []


def test_removed_format_can_return(lib, service, tmp_path):
    i = lib.add_file(epub(tmp_path / "a.epub"))["book"]
    lib.add_format(i, service.produce(i, "azw3"), "azw3", made=True)
    token = lib.remove_format(i, "azw3")
    assert lib.trash_list()[0]["only"] == "AZW3 file"
    assert lib.restore([token])["ids"] == [i] and lib.file(i, "azw3").is_file()


@pytest.mark.parametrize("step", ["delete", "rename", "restore", "create"])
def test_a_crash_between_disk_and_catalogue_heals(tmp_path, step):
    """The process dies at COMMIT, after the files have moved."""
    script = f"""
import os, sys
sys.path.insert(0, {str(__import__('pathlib').Path(__file__).parent)!r})
from helpers import epub
from quire.library import Library
from quire.meta import Meta
lib = Library(sys.argv[1])
i = lib.add_file(epub(sys.argv[2]))["book"]
tokens = lib.delete([i])["tokens"] if {step!r} == "restore" else None
class Dying:
    def __init__(self, con): self.con = con
    def __getattr__(self, k): return getattr(self.con, k)
    def execute(self, sql, *a):
        if sql == "COMMIT" and {step!r} != "create": os._exit(3)
        return self.con.execute(sql, *a)
lib._local.con = Dying(lib.db)
if {step!r} == "delete": lib.delete([i])
if {step!r} == "rename": lib.update(i, {{"title": "Other", "authors": ["New Person"]}})
if {step!r} == "restore": lib.restore(tokens)
lib._create(Meta(title="Empty", authors=["X"])); os._exit(3)
"""
    import subprocess
    import sys
    code = subprocess.run([sys.executable, "-c", script, str(tmp_path / "lib"), str(tmp_path / "a.epub")], cwd=__import__("os").getcwd()).returncode
    assert code == 3
    lib = Library(tmp_path / "lib")
    try:
        if step == "restore":
            (token,) = [t["token"] for t in lib.trash_list()]
            lib.add_file(epub(tmp_path / "z.epub", title="Takes the number"))
            assert len(lib.restore([token])["ids"]) == 1
        books = [b for b in lib.search()["books"] if b["title"] != "Takes the number"]
        assert [b["title"] for b in books] == ["The Test Book"]
        assert lib.file(books[0]["id"], "epub").read_bytes() == (tmp_path / "a.epub").read_bytes()
        lib.update(books[0]["id"], {"title": "Again"})
        assert lib.file(books[0]["id"], "epub").is_file()
    finally:
        lib.close()


def test_highlights_find_their_book_later(lib, tmp_path):
    items = clippings.parse("The Test Book (Zoë Ünïcode)\n- Your Highlight on page 2 | Added on x\n\nhi\n==========\n".encode())
    assert lib.add_clippings(items) == 1
    i = lib.add_file(epub(tmp_path / "a.epub"))["book"]
    assert len(lib.clippings(i)) == 1
    lib.delete([i])
    j = lib.add_file(tmp_path / "a.epub")["book"]
    assert len(lib.clippings(j)) == 1


def test_one_bad_clipping_does_not_spoil_the_rest():
    good = CLIPS.encode()
    items = clippings.parse(good + b"Bad\r\n- Your Highlight on page 1 | x\r\n\r\ncaf\xe9\r\n==========\r\n")
    assert [c.key for c in items[:4]] == [c.key for c in clippings.parse(good)] and items[4].text == "café"
    (c,) = clippings.parse("本 (著者)\n- 23ページ|位置No. 344-345のハイライト |作成日: 2020年\n\n文\n==========\n".encode())
    assert (c.kind, c.page, c.location) == ("highlight", "23", "344-345")


def test_calibre_details(service, lib, tmp_path):
    test_calibre_import(service, lib, tmp_path)
    root = tmp_path / "Calibre"
    b = lib.search()["books"][0]
    lib.delete([b["id"]])
    (root / "A" / "B (1)" / "cover.jpg").write_bytes(b"\xff\xd8\xff broken")
    epub(root / "A" / "B (1)" / "B - A.original_epub", title="Old one")
    db = sqlite3.connect(root / "metadata.db")
    db.executescript("INSERT INTO data VALUES(2,1,'ORIGINAL_EPUB',1,'B - A'); INSERT INTO data VALUES(3,1,'RTF',1,'B - A');"
                     "UPDATE ratings SET rating=5; UPDATE books SET sort='ZZ', author_sort='YY'")
    db.close()
    view = wait(service.import_path(str(root)))
    assert view["ok"] == 1 and "RTF" in view["results"][0]["message"], view
    b = lib.book(view["results"][0]["book"])
    assert (b["title_sort"], b["author_sort"], b["rating"], len(b["formats"])) == ("ZZ", "YY", 3, 1)
    assert lib.file(b["id"], "epub").read_bytes() == (root / "A" / "B (1)" / "B - A.epub").read_bytes()
    assert wait(service.import_path(str(root)))["results"][0]["result"] == "duplicate"


def test_what_is_being_read_comes_first(lib, tmp_path):
    ids = [lib.add_file(epub(tmp_path / f"{t}.epub", title=t))["book"] for t in ("Apple", "Banana", "Cherry", "Damson")]
    for n, status in ((1, "read"), (2, "reading"), (3, "reading")):
        lib.update(ids[n], {"status": status})
    def titles(**how):
        return [b["title"] for b in lib.search(sort="title", **how)["books"]]
    assert titles(desc=False, reading_first=True) == ["Cherry", "Damson", "Apple", "Banana"]
    assert titles(desc=True, reading_first=True) == ["Damson", "Cherry", "Banana", "Apple"]
    assert titles(desc=False, reading_first=True, offset=1, limit=2) == ["Damson", "Apple"]
    assert titles(desc=False) == ["Apple", "Banana", "Cherry", "Damson"]


def test_books_by_length_and_any_of_several(lib, tmp_path):
    a, b, c = (lib.add_file(epub(tmp_path / f"{n}.epub", title=n, author="X"))["book"] for n in ("One", "Two", "Three"))
    with lib.tx() as db:
        db.executemany("INSERT INTO edges VALUES(?,?,'[]','')", [(a, 90000), (b, 20000)])
    lib.update(a, {"status": "reading"}), lib.update(b, {"status": "read"})
    titles = lambda **how: [x["title"] for x in lib.search(**how)["books"]]  # noqa: E731
    assert titles(sort="length", desc=False) == ["Two", "One", "Three"] and titles(sort="length", desc=True) == ["One", "Two", "Three"]
    assert titles(query="words:<=45000") == ["Two"] and titles(query="words:>=45000 words:<=99000") == ["One"]
    assert set(titles(query='status:"reading,read"')) == {"One", "Two"} and set(titles(query='status:"unread,read"')) == {"Two", "Three"}
    assert titles(query='format:"pdf,mobi"') == [] and len(titles(query='format:"pdf,epub"')) == 3


def test_a_cover_keeps_its_address_until_it_changes(lib, tmp_path):
    a = lib.add_file(epub(tmp_path / "a.epub", title="One", author="X"))["book"]
    lib.set_cover(a, png("green", (200, 300), "JPEG"))
    was = lib.book(a)
    lib.update(a, {"rating": 4})
    assert lib.book(a)["art"] == was["art"] and lib.book(a)["modified"] != was["modified"]


def test_search_ignores_accents_everywhere(lib, tmp_path):
    i = lib.add_file(epub(tmp_path / "a.epub", title="Don’t Look"))["book"]
    lib.update(i, {"tags": ["Étude"], "series": "Жук"})
    for q in ("don't", "author:zoe", "author:ZOË", "tag:étude", "series:жук", "status:Unread", "title:don't"):
        assert lib.search(q)["total"] == 1, q
    assert lib.bulk([i, 999, i], {"remove_tags": ["etude"]})["changed"] == 2 and lib.book(i)["tags"] == ["Étude"]


def test_amazon_folder_keeps_every_book(service, lib, tmp_path):
    ids = [lib.add_file(epub(tmp_path / f"{n}.epub", title=f"The Chronicles of the Unwritten Kingdom, Volume {n}"))["book"] for n in range(4)]
    seen = []
    view = wait(service.amazon_folder(ids, lambda f: seen.extend(f.iterdir())))
    assert view["ok"] == 4 and len(seen) == 4


def test_damaged_catalogue_is_reported(tmp_path):
    lib = Library(tmp_path / "lib")
    lib.add_file(epub(tmp_path / "a.epub"))
    lib.close()
    Library(tmp_path / "lib").close()
    copy = next((tmp_path / "lib" / ".quire" / "backups").glob("*.db"))
    db = tmp_path / "lib" / ".quire" / "library.db"
    db.write_bytes(db.read_bytes()[:3000] + b"\xff" * 20000)
    with pytest.raises(sqlite3.DatabaseError):
        Library(tmp_path / "lib")
    db.write_bytes(copy.read_bytes())
    lib = Library(tmp_path / "lib")
    assert lib.search()["total"] == 1
    lib.close()


def test_categories(tmp_path):
    lib = Library(tmp_path / "lib")
    a, b = (lib.add_file(epub(tmp_path / f"{t}.epub", title=t, chapters=n))["book"] for n, t in ((1, "One"), (2, "Two")))
    work = lib.save_category(None, " Work ", "purple", None)
    deep = lib.save_category(None, "Essays", "nonsense", work)
    lib.shelve(work, [a])
    lib.shelve(deep, [a, b, 999])
    got = lib.categories()
    assert [(c["name"], c["depth"], c["count"], c["colour"]) for c in got] == [("Work", 0, 2, "purple"), ("Essays", 1, 2, "blue")]
    assert lib.search(f"category:{work}")["total"] == 2 and lib.search("category:essa")["total"] == 2 and lib.search("-category:work")["total"] == 1
    assert lib.search("category:99999999999999999999999")["total"] == 0
    for bad in ((None, "work", "blue", None), (work, "Work", "blue", deep), (work, "Work", "blue", work), (None, " ", "blue", None), (None, "x", "blue", 77), (None, "x", "blue", "1")):
        with pytest.raises(QuireError):
            lib.save_category(*bad)
    lib.save_category(deep, "Essays", "green", work)
    token = lib.delete([a])["tokens"]
    assert lib.categories()[0]["count"] == 1
    (a,) = lib.restore(token)["ids"]
    assert lib.book(a)["categories"] == [work, deep]
    lib.shelve(deep, [a], into=False)
    lib.delete_category(work)
    assert [(c["name"], c["depth"], c["count"]) for c in lib.categories()] == [("Essays", 0, 1)] and lib.search()["total"] == 2


def test_tags_inside_categories(tmp_path):
    lib = Library(tmp_path / "lib")
    a, b, c = (lib.add_file(epub(tmp_path / f"{t}.epub", title=t, chapters=n))["book"] for n, t in ((1, "One"), (2, "Two"), (3, "Three")))
    lib.update(a, {"tags": ["Sea", "Old"]})
    lib.update(b, {"tags": ["sea"]})
    lib.update(c, {"tags": []})
    work = lib.save_category(None, "Work", "blue", None)
    deep = lib.save_category(None, "Deep", "red", work)
    lib.shelve(deep, [a, c])
    lib.place_tags(["SEA"], deep)
    assert [(x["name"], x["count"]) for x in lib.categories()] == [("Work", 3), ("Deep", 3)]  # each book once
    assert {t["name"].lower(): t["category"] for t in lib.facets()["tags"]} == {"sea": deep, "old": None}
    assert lib.search(f"category:{work}")["total"] == 3 and lib.search("category:deep")["total"] == 3 and lib.search("-category:deep")["total"] == 0
    lib.update(b, {"tags": []})
    top = lib.categories()[0]
    assert top["count"] == 2 and {x["id"] for x in top["books"]} == {a, c} and top["latest"] and top["by"]
    lib.place_tags(["sea", "old"], work)  # a tag is in one place at a time
    assert {t["category"] for t in lib.facets()["tags"]} == {work}
    lib.save_category(deep, "Deep", "red", None)
    lib.place_tags(["Old"], deep)
    lib.save_category(deep, "Deep", "red", work)
    lib.delete_category(deep)  # what is inside moves up
    assert {t["category"] for t in lib.facets()["tags"]} == {work} and lib.categories()[0]["count"] == 1
    lib.delete_category(work)
    assert {t["category"] for t in lib.facets()["tags"]} == {None} and lib.search()["total"] == 3
    with pytest.raises(QuireError):
        lib.place_tags(["Sea"], 99)


def test_a_folder_knows_what_is_finished_and_what_is_loved(tmp_path):
    lib = Library(tmp_path / "lib")
    a, b = (lib.add_file(epub(tmp_path / f"{t}.epub", title=t, chapters=n))["book"] for n, t in ((1, "One"), (2, "Two")))
    work = lib.save_category(None, "Work", "blue", None)
    lib.shelve(work, [a, b])
    lib.set_cover(a, png())
    lib.update(a, {"status": "read"})
    row = lib.categories()[0]
    assert (row["count"], row["read"], row["best"]) == (2, 1, None)
    lib.update(a, {"rating": 5})
    lib.update(b, {"status": "read"})
    row = lib.categories()[0]
    assert row["read"] == 2 and row["best"]["id"] == a


def test_a_folder_keeps_the_symbol_picked_for_it(tmp_path):
    lib = Library(tmp_path / "lib")
    one = lib.save_category(None, "Work", "blue", None)
    assert lib.categories()[0]["symbol"] == ""
    lib.save_category(one, "Work", "blue", None, "star")
    lib.save_category(one, "Work", "red", None)  # as the right-click menu paints it
    assert (lib.categories()[0]["symbol"], lib.categories()[0]["colour"]) == ("star", "red")
    for bad in ("Star!", "x" * 21, 5):
        with pytest.raises(QuireError):
            lib.save_category(one, "Work", "red", None, bad)
    lib.save_category(one, "Work", "red", None, "")
    assert lib.categories()[0]["symbol"] == ""
    lib.db.execute("ALTER TABLE categories DROP COLUMN symbol")  # a library from before there were any
    lib.close()
    lib = Library(tmp_path / "lib")
    assert lib.categories()[0]["name"] == "Work" and lib.categories()[0]["symbol"] == ""
    lib.close()
