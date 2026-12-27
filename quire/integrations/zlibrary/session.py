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


def main() -> None:
    out, sys.stdout = sys.stdout, sys.stderr  # whatever the search program prints stays out of the answers

    def say(answer: dict) -> None:
        out.write(json.dumps(answer) + "\n")
        out.flush()

    if json.loads((SERVER / "package.json").read_text(encoding="utf-8"))["version"] != "1.4.0":
        return say({"ready": False, "code": "version"})
    sys.path[:0] = [str(SERVER), str(SERVER / "lib")]
    import python_bridge as bridge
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
