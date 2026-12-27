"""The books everybody knows that the first-time guide shows, and their covers.

Setting Quire up fetches the covers, so that they are on the computer before the guide opens. Whatever is missing then is fetched when Quire starts."""
import io
import logging
import threading
import time
from pathlib import Path

from PIL import Image

from . import online, tools

# Title, author, the number of its cover at Open Library, and the colour it is drawn in without one.
BOOKS = [
    ("Harry Potter and the Philosopher\u2019s Stone", "J. K. Rowling", 15155833, "#7c2f6b"), ("Project Hail Mary", "Andy Weir", 11200092, "#7a2413"),
    ("The Midnight Library", "Matt Haig", 10313767, "#1c2f55"), ("Atomic Habits", "James Clear", 12539702, "#b59a6a"),
    ("The Alchemist", "Paulo Coelho", 7414780, "#c8451f"), ("Dune", "Frank Herbert", 11481354, "#4a3d17"),
    ("Fourth Wing", "Rebecca Yarros", 14407898, "#b98c4c"), ("The Great Gatsby", "F. Scott Fitzgerald", 14314120, "#1d4a66"),
    ("Where the Crawdads Sing", "Delia Owens", 8362947, "#d9704f"), ("Sapiens", "Yuval Noah Harari", 8634250, "#b5432e"),
    ("Circe", "Madeline Miller", 8739376, "#c07a1a"), ("The Hobbit", "J. R. R. Tolkien", 8406766, "#4b7f4a"),
    ("It Ends with Us", "Colleen Hoover", 10473609, "#a35a95"), ("Gone Girl", "Gillian Flynn", 12272568, "#33475b"),
    ("Educated", "Tara Westover", 8314077, "#b8402b"), ("Normal People", "Sally Rooney", 8794265, "#4f8f4a"),
    ("A Game of Thrones", "George R. R. Martin", 9269962, "#5b2323"), ("The Handmaid\u2019s Tale", "Margaret Atwood", 8231851, "#8a2a2a"),
    ("The Hunger Games", "Suzanne Collins", 12878880, "#6b5120"), ("The Da Vinci Code", "Dan Brown", 9255229, "#8d1f1f"),
    ("Thinking, Fast and Slow", "Daniel Kahneman", 13290711, "#8f8a7a"),
]
_lock, _going = threading.Lock(), {}


def cover(ident: int) -> Path:
    return tools._home().parent / "welcome" / f"{int(ident)}.jpg"


def books() -> list[dict]:
    return [{"key": f"known-{i}", "title": title, "authors": [author], "colour": colour, "cover": f"https://covers.openlibrary.org/b/id/{i}-L.jpg",
             "here": cover(i).exists()} for title, author, i, colour in BOOKS]


def _get(ident: int) -> None:
    try:
        picture = Image.open(io.BytesIO(online.fetch_cover(f"https://covers.openlibrary.org/b/id/{ident}-L.jpg"))).convert("RGB")
        picture.thumbnail((400, 600))
        path = cover(ident)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(f".{threading.get_ident()}.part")
        picture.save(part, "JPEG", quality=86)
        part.replace(path)
    except Exception as e:  # drawn in its colour then, and fetched another time
        logging.getLogger("quire").info("no cover for the guide: %s", type(e).__name__)
    finally:
        with _lock:
            _going.pop(ident, None)


def fetch(seconds: float = 0) -> None:
    """Fetch the covers that aren't here, all at once, and wait for them for so long at most."""
    with _lock:
        for _, _, ident, _ in BOOKS:
            if ident not in _going and not cover(ident).exists():
                _going[ident] = threading.Thread(target=_get, args=(ident,), daemon=True, name="welcome")
                _going[ident].start()
        going = list(_going.values())
    end = time.monotonic() + seconds
    for t in going:
        t.join(max(0, end - time.monotonic()))


if __name__ == "__main__":
    fetch(20)
