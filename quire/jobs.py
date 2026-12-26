"""Background work the interface can watch and cancel."""
from __future__ import annotations

import itertools
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from .util import QuireError

log = logging.getLogger("quire")


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, number: int, kind: str, label: str, total: int):
        self.id, self.kind, self.label, self.total = number, kind, label, total
        self.done, self.fraction, self.current = 0, 0.0, ""
        self.state = "waiting"  # waiting, running, done, failed, cancelled
        self.error = ""
        self.results: list[dict] = []
        self.finished = 0.0
        self._cancel = threading.Event()

    def check(self) -> None:
        if self._cancel.is_set():
            raise Cancelled

    def step(self, current: str) -> None:
        """Begin the next item."""
        self.check()
        self.current, self.fraction = current, 0.0

    def progress(self, fraction: float) -> None:
        self.check()
        self.fraction = fraction

    def tick(self) -> None:
        """One more step done, with nothing to report about it."""
        self.done += 1
        self.fraction = 0.0

    def finish(self, title: str, ok: bool, message: str = "", **more) -> None:
        self.results.append({"title": title, "ok": ok, "message": message, **more})
        self.done += 1
        self.fraction = 0.0

    def cancel(self) -> None:
        self._cancel.set()

    def view(self) -> dict:
        whole = (self.done + self.fraction) / self.total if self.total else 0
        return {"id": self.id, "kind": self.kind, "label": self.label, "state": self.state, "done": self.done,
                "total": self.total, "current": self.current, "percent": round(100 * min(1, whole)),
                "error": self.error, "results": self.results if self.state not in ("waiting", "running") else [],
                "ok": sum(r["ok"] for r in self.results), "failed": sum(not r["ok"] for r in self.results)}


class Jobs:
    def __init__(self):
        self._pools = {name: ThreadPoolExecutor(1, thread_name_prefix=name) for name in ("library", "device", "mail", "online", "lookup", "ideas", "setup")}
        self._jobs: dict[int, Job] = {}
        self._numbers = itertools.count(1)
        self._lock = threading.Lock()
        self.after = lambda job: None  # told of every job that ran

    def start(self, pool: str, kind: str, label: str, total: int, work, unused=None) -> Job:
        """Queue work(job). unused() runs instead if it is cancelled before it begins."""
        job = Job(next(self._numbers), kind, label, total)
        with self._lock:
            old = [j for j in self._jobs.values() if j.finished and time.monotonic() - j.finished > 600]
            for j in old:
                del self._jobs[j.id]
            self._jobs[job.id] = job

        def run():
            if job._cancel.is_set():
                if unused:
                    unused()
                job.state = "cancelled"
                job.finished = time.monotonic()
                return
            job.state = "running"
            try:
                work(job)
                state = "done"
            except Cancelled:
                state = "cancelled"
            except QuireError as e:
                state, job.error = "failed", str(e)
            except Exception as e:
                log.exception("job %s failed", kind)
                state, job.error = "failed", f"Something went wrong ({type(e).__name__}: {e})."
            job.current, job.finished = "", time.monotonic()
            job.state = state
            self.after(job)
        self._pools[pool].submit(run)
        return job

    def get(self, number: int) -> Job | None:
        return self._jobs.get(number)

    def views(self, ids: set[int] | None = None) -> list[dict]:
        with self._lock:
            return [j.view() for j in self._jobs.values() if ids is None or j.id in ids]

    def shutdown(self, patience: float = 8) -> bool:
        """Cancel everything. True when all of it stopped in time."""
        jobs, end = list(self._jobs.values()), time.monotonic() + patience
        for j in jobs:
            j.cancel()
        for p in self._pools.values():
            p.shutdown(wait=False, cancel_futures=True)
        while any(j.state == "running" for j in jobs):
            if time.monotonic() > end:
                return False
            time.sleep(0.02)
        return True


def each(job: Job, items, name, work) -> None:
    """Run work(item) for every item; one failure is recorded and the rest carry on."""
    for item in items:
        title = name(item)
        job.step(title)
        try:
            extra = work(item) or {}
            job.finish(extra.pop("title", title), True, **extra)
        except QuireError as e:
            job.finish(title, False, str(e))
        except Cancelled:
            raise
        except Exception as e:
            log.exception("%s: %s", job.kind, title)
            job.finish(title, False, f"Something went wrong ({type(e).__name__}: {e}).")
