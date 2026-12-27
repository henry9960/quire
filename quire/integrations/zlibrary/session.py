"""Keeps one signed-in Z-Library connection open, for as long as Quire holds this program's input open.

It runs with the search program's own Python. Every line in is {"id", "operation", "args"} and every line out {"id", "ok", "data" or "code"}.
Signing in for each search took most of the time, and Z-Library only allows about ten sign-ins an hour. What went wrong is only passed on
as a code, as in protocol.mjs: the messages can contain a login or a whole web page."""
import asyncio
import functools
import json
import os
import re
import sys
import threading
from pathlib import Path

SERVER = Path(__file__).resolve().parent / "node_modules" / "zlibrary-mcp"
# Z-Library's addresses that answer programs, the usual one first. Checked on 27 December 2026. Its others (z-lib.sk, 1lib.sk and so on) only let browsers in.
ADDRESSES = ("z-library.ec", "z-lib.gd", "z-lib.gl", "z-lib.by", "zlib.bz", "z-library.qa", "z-library.website")
CODES = (("blocked", r"diamwall|cloudflare|anti.bot|browser check"),
         ("unreachable", r"^Connect(?:Error|Timeout)|getaddrinfo|nodename nor servname|name resolution|connection attempts failed|certificate_verify"),
         ("html", r"expected json|non-json|jsondecodeerror|unexpected token.*<|html instead"),
         ("rate", r"HTTP\D{0,15}429|status(?: code)?\D{0,15}429|429 Too Many|rate.limit"),
         ("unavailable", r"HTTP\D{0,15}503|status(?: code)?\D{0,15}503|503 Service"),
         ("link", r"no download link|empty file|(?:404|410) (?:not found|gone)"),
         ("auth", r"client error '4.*/user/login|credentials|login failed|sign.in|unauthorized|401|403"),
         ("timeout", r"timed?\s*out|timeout"))


def code_of(error: BaseException) -> str:
    said = f"{type(error).__name__}: {error}"
    return next((code for code, like in CODES if re.search(like, said, re.I)), "upstream")


def kind_of(error: BaseException) -> str:
    """What sort of thing went wrong, for Quire's log. Never its words."""
    number = getattr(getattr(error, "response", None), "status_code", None) or getattr(error, "errno", None)
    return f"{type(error).__name__} {number}" if isinstance(number, int) else type(error).__name__


async def address(answers) -> str:
    """The first address that answers. When the usual one doesn't, the others are asked all at once, so that a network that blocks them costs one wait."""
    if pinned := os.environ.get("ZLIBRARY_EAPI_DOMAIN", "").strip():
        return pinned
    first, *others = ADDRESSES
    if await answers(first):
        return first
    asked = [asyncio.create_task(answers(a)) for a in others]
    try:
        for a, task in zip(others, asked, strict=True):
            if await task:
                return a
    finally:
        for task in asked:
            task.cancel()
    return first  # signing in there says what is wrong


async def better(answers, advertised, current: str) -> str:
    """The address to go on with after signing in: the first of those Z-Library advertises to answer, or the one that already works."""
    names = [d if isinstance(d, str) else str(d.get("domain") or "") for d in advertised or []]
    names = [n for n in names if re.fullmatch(r"[a-z0-9.-]+", n)]
    if not names or current in names:
        return current

    async def yes(name):
        if not await answers(name):
            raise LookupError
        return name
    asked = [asyncio.create_task(yes(n)) for n in names]
    try:
        for one in asyncio.as_completed(asked, timeout=3):
            try:
                return await one
            except LookupError:
                pass
    except asyncio.TimeoutError:  # a name of its own until Python 3.11
        pass
    finally:
        for task in asked:
            task.cancel()
        await asyncio.gather(*asked, return_exceptions=True)
    return current


def main() -> None:
    out, sys.stdout = sys.stdout, sys.stderr  # whatever the search program prints stays out of the answers

    def say(answer: dict) -> None:
        out.write(json.dumps(answer) + "\n")
        out.flush()

    if json.loads((SERVER / "package.json").read_text(encoding="utf-8"))["version"] != "1.4.0":
        return say({"ready": False, "code": "version"})
    sys.path[:0] = [str(SERVER), str(SERVER / "lib")]
    import python_bridge as bridge
    from zlibrary.eapi import probe_eapi_domain
    bridge.resolve_eapi_domain = lambda: address(probe_eapi_domain)
    bridge.select_advertised_domain = lambda advertised, current, **_: better(probe_eapi_domain, advertised, current)
    # Quire names the books itself. The website's names can be so long that Windows can't save the file.
    bridge.create_unified_filename = lambda book, **_: f"named.{re.sub('[^a-z0-9]', '', str(book.get('extension')).lower()) or 'bin'}"
    say({"ready": True})
    signing_in = None

    async def signed_in(old=None):
        """The open connection, or a new one in place of the old one. Those who ask at the same time share it."""
        nonlocal signing_in
        async with signing_in:
            client = bridge._eapi_client
            if client is None or client is old:
                bridge._eapi_client = None
                client = await bridge.initialize_eapi_client()
                client.download_file = functools.partial(client.download_file, filename="book")
            return client

    async def run(operation: str, args: dict) -> dict:
        if operation == "search":
            return await bridge.search(args["query"], count=args["count"], languages=[], content_types=[])
        return await bridge.download_book(args["bookDetails"], args["outputDir"], process_for_rag=False)

    async def answer(asked: dict) -> None:
        try:
            fresh = bridge._eapi_client is None
            client = await signed_in()
            try:
                data = await run(asked["operation"], asked["args"])
            except Exception as e:
                if fresh or code_of(e) in ("rate", "blocked", "unavailable"):
                    raise
                await signed_in(client)  # it may only have been signed out meanwhile
                data = await run(asked["operation"], asked["args"])
            say({"id": asked["id"], "ok": True, "data": data})
        except Exception as e:
            say({"id": asked["id"], "ok": False, "code": code_of(e), "kind": kind_of(e)})

    async def serve() -> None:
        nonlocal signing_in
        signing_in, loop, tasks = asyncio.Lock(), asyncio.get_running_loop(), set()

        def begin(asked: dict) -> None:
            task = loop.create_task(answer(asked))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

        def listen() -> None:
            for line in sys.stdin.buffer:
                loop.call_soon_threadsafe(begin, json.loads(line))
            os._exit(0)  # Quire is done with it, or gone
        threading.Thread(target=listen, daemon=True).start()
        await asyncio.Event().wait()
    asyncio.run(serve())


if __name__ == "__main__":
    main()
