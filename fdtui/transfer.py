"""The transfer queue. Jobs run one at a time, either through FDT or through lftp."""

from __future__ import annotations

import asyncio
import itertools
import os
import posixpath
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

from . import fdt
from .connection import Connection
from .fs import WalkItem
from .fs.local import walk_tree
from .fs.lftp import lq, run_lftp_batch
from .verify import VerifyUnavailable, verify_files

UP = "up"
DOWN = "down"
COPY = "copy"
MOVE = "move"  # copy, then delete the source once the copy (and any verification) succeeded


STALL_ATTEMPTS = 3  # FDT runs per batch when the client stalls (see run_fdt_job)


class State(str, Enum):
    QUEUED = "Queued"
    RUNNING = "Running"
    VERIFYING = "Verifying"
    DONE = "Done"
    FAILED = "Failed"
    STOPPED = "Stopped"


@dataclass
class Job:
    id: int
    direction: str  # UP (local -> remote) or DOWN (remote -> local)
    name: str
    src: str  # absolute path on the source side
    dest_dir: str  # absolute directory on the destination side
    is_dir: bool
    conn: Connection
    size: int = 0  # total bytes; for directories, known once the tree is walked
    done_bytes: float = 0  # bytes in finished batches
    cur_bytes: float = 0  # estimated bytes of the running batch
    rate: float = 0  # bytes per second
    state: State = State.QUEUED
    error: str = ""
    detail: str = ""  # e.g. "dir 3/12"
    done_batches: set[str] = field(default_factory=set)
    started: float | None = None
    verify: bool = False  # sha256-check the files after the transfer
    verified: bool | None = None  # None: not checked
    files: list[str] = field(default_factory=list)  # relative to the source's parent dir
    action: str = COPY
    started_at: datetime | None = None  # wall clock, for the activity log
    ended_at: datetime | None = None

    @property
    def method(self) -> str:
        return "fdt" if self.conn.info.is_fdt else self.conn.info.scheme

    @property
    def transferred(self) -> float:
        return self.done_bytes + self.cur_bytes

    @property
    def percent(self) -> float | None:
        if self.state in (State.DONE, State.VERIFYING):
            return 100.0
        if self.size <= 0:
            return None
        return min(100.0, 100.0 * self.transferred / self.size)


Notify = Callable[[], None]


class TransferQueue:
    def __init__(self, notify: Notify, log: fdt.LogFn, on_finished: Callable[[Job], None] | None = None):
        self.notify = notify
        self.log = log
        self.on_finished = on_finished  # called when a job ends: done, failed or stopped
        self.jobs: list[Job] = []
        self.current: Job | None = None
        self._ids = itertools.count(1)
        self._task: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def add(self, direction: str, src: str, dest_dir: str, name: str, is_dir: bool, size: int,
            conn: Connection, verify: bool = False, action: str = COPY) -> Job:
        job = Job(next(self._ids), direction, name, src, dest_dir, is_dir, conn, size=0 if is_dir else size,
                  verify=verify, action=action)
        self.jobs.append(job)
        self.notify()
        return job

    def start(self) -> bool:
        if self.running:
            return False
        if not any(j.state in (State.QUEUED, State.STOPPED) for j in self.jobs):
            return False
        self._task = asyncio.create_task(self._loop())
        self.notify()
        return True

    async def stop(self) -> None:
        """Stop the queue, aborting the running transfer. Finished directories are kept."""
        task, self._task = self._task, None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self.notify()

    def remove(self, job: Job) -> bool:
        if job is self.current:
            return False
        self.jobs.remove(job)
        self.notify()
        return True

    def move(self, job: Job, delta: int) -> bool:
        """Move a job up (delta < 0, sooner) or down (later) in the queue."""
        i = self.jobs.index(job)
        j = max(0, min(len(self.jobs) - 1, i + delta))
        if i == j:
            return False
        self.jobs.insert(j, self.jobs.pop(i))
        self.notify()
        return True

    def requeue(self, job: Job) -> None:
        if job.state in (State.FAILED, State.STOPPED, State.DONE):
            if job.state == State.DONE:
                job.done_batches.clear()
                job.done_bytes = 0
            job.state, job.error, job.verified = State.QUEUED, "", None
            self.notify()

    def clear_finished(self) -> None:
        self.jobs = [j for j in self.jobs if j.state not in (State.DONE,)]
        self.notify()

    def drop_connection(self, conn: Connection) -> None:
        """Forget queued jobs for a connection that is going away."""
        self.jobs = [j for j in self.jobs if j.conn is not conn or j.state == State.DONE]
        self.notify()

    async def _loop(self) -> None:
        while True:
            job = next((j for j in self.jobs if j.state in (State.QUEUED, State.STOPPED)), None)
            if job is None:
                self.log("info", "Transfer queue finished")
                break
            await self._run(job)
        self.current = None
        self._task = None
        self.notify()

    async def _run(self, job: Job) -> None:
        self.current = job
        job.state, job.error, job.rate = State.RUNNING, "", 0
        job.started = time.monotonic()
        job.started_at, job.ended_at = datetime.now(), None
        arrow = "→" if job.direction == UP else "←"
        self.log("info", f"#{job.id} {arrow} {job.name} via {job.method}")
        self.notify()
        try:
            if job.conn.closed:
                raise fdt.FdtError("connection was closed")
            if job.conn.info.is_fdt:
                await run_fdt_job(job, self.notify, self.log)
            else:
                await run_lftp_job(job, self.notify, self.log)
            if job.verify:
                await verify_job(job, self.notify, self.log)
            if job.action == MOVE:
                try:
                    await remove_source(job, self.log)
                except Exception as e:  # noqa: BLE001
                    raise RuntimeError(f"copied, but removing the source failed: {e}") from e
        except asyncio.CancelledError:
            job.state, job.rate, job.cur_bytes = State.STOPPED, 0, 0
            job.ended_at = datetime.now()
            self.log("warn", f"#{job.id} {job.name} stopped")
            self.current = None
            self._finished(job)
            raise
        except Exception as e:  # noqa: BLE001 - any failure fails the job, the queue goes on
            job.state, job.error, job.rate, job.cur_bytes = State.FAILED, str(e), 0, 0
            self.log("error", f"#{job.id} {job.name} failed: {e}")
        else:
            job.state, job.rate, job.cur_bytes = State.DONE, 0, 0
            job.done_bytes = max(job.done_bytes, job.size)
            secs = time.monotonic() - (job.started or time.monotonic())
            note = ", sha256 verified" if job.verified else ""
            note += ", source removed" if job.action == MOVE else ""
            self.log("ok", f"#{job.id} {job.name} done ({human_size(job.size)} in {secs:.0f}s{note})")
        job.ended_at = datetime.now()
        self.current = None
        self._finished(job)
        self.notify()

    def _finished(self, job: Job) -> None:
        if self.on_finished:
            try:
                self.on_finished(job)
            except Exception as e:  # noqa: BLE001 - never let logging break the queue
                self.log("error", f"activity log: {e}")


# -- FDT jobs -----------------------------------------------------------------


async def _walk(job: Job) -> list[WalkItem]:
    if not job.is_dir:
        return [WalkItem(job.name, False, job.size)]
    if job.direction == UP:
        return await asyncio.to_thread(walk_tree, job.src)
    items = await job.conn.fs.walk(job.src)
    if job.conn.fs.skipped_links:
        job_log = f"skipped {len(job.conn.fs.skipped_links)} symlink(s) under {job.src}"
        job.detail = job_log
    return items


async def run_fdt_job(job: Job, notify: Notify, log: fdt.LogFn) -> None:
    conn = job.conn
    assert conn.fdt_server
    await conn.fdt_server.start()

    items = await _walk(job)
    job.files = [i.rel for i in items if not i.is_dir]
    src_parent = posixpath.dirname(job.src.rstrip("/")) or "/"
    batches, dirs = fdt.plan_batches(items, src_parent, job.dest_dir)
    job.size = sum(b.size for b in batches)
    if job.detail:
        log("warn", f"#{job.id} {job.detail}")

    # FDT creates directories that receive files; create the empty ones ourselves.
    with_files = {b.dest_dir for b in batches}
    empty = [d for d in dirs if d not in with_files]
    if empty:
        if job.direction == UP:
            for d in empty:
                await conn.fs.mkdir(d)
        else:
            for d in empty:
                await asyncio.to_thread(os.makedirs, d, exist_ok=True)

    todo = [b for b in batches if b.key not in job.done_batches]
    job.done_bytes = sum(b.size for b in batches if b.key in job.done_batches)
    for n, batch in enumerate(todo, 1):
        job.cur_bytes = 0
        job.detail = f"dir {n}/{len(todo)}" if len(todo) > 1 else ""
        notify()

        def on_progress(p: fdt.Progress, batch: fdt.Batch = batch) -> None:
            # FDT reports every second: integrate the rate, and prefer its
            # percentage once it starts reporting one (after 20 s).
            est = batch.size * p.percent / 100 if p.percent is not None else job.cur_bytes + p.rate_bps
            job.cur_bytes = min(float(batch.size), est)
            job.rate = p.rate_bps
            notify()

        for attempt in range(1, STALL_ATTEMPTS + 1):
            try:
                await conn.fdt_server.start()
                await fdt.run_client(conn.cfg, conn.info.host, batch, job.direction == DOWN, log, on_progress)
                break
            except fdt.FdtStalled as e:
                # FDT 0.27's standalone server sometimes can't open a transfer
                # port ("Address already in use"), most reliably after an aborted
                # session, and the client then hangs. The port is picked at random
                # from port..port+100, so it can strike twice in a row: restart the
                # server and retry, a few times.
                await conn.fdt_server.stop()
                if attempt == STALL_ATTEMPTS:
                    raise
                log("warn", f"#{job.id} {e}; restarting the remote FDT server and retrying")
                job.cur_bytes = 0
            except BaseException:
                # Stopped by the user, or failed: start from a clean server next time.
                await conn.fdt_server.stop()
                raise
        job.done_batches.add(batch.key)
        job.done_bytes += batch.size
        job.cur_bytes = 0
        notify()
    job.detail = ""


# -- lftp jobs (sftp://, ftp://, ...) ----------------------------------------------


def _local_size(path: str) -> int:
    if os.path.isfile(path):
        return os.path.getsize(path)
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(dirpath, f))
            except OSError:
                pass
    return total


async def run_lftp_job(job: Job, notify: Notify, log: fdt.LogFn) -> None:
    """Transfer with a separate lftp process, so browsing stays responsive.

    Progress comes from the size of the destination: on local disk for
    downloads, and asked for over the browsing session for uploads.
    """
    conn = job.conn
    target = posixpath.join(job.dest_dir, job.name)
    items = await _walk(job)
    job.files = [i.rel for i in items if not i.is_dir]
    if job.is_dir:
        job.size = sum(i.size for i in items)
    if job.direction == DOWN:
        cmd = f"mirror {lq(job.src)} {lq(target)}" if job.is_dir else f"get {lq(job.src)} -o {lq(target)}"
    else:
        cmd = f"mirror -R {lq(job.src)} {lq(target)}" if job.is_dir else f"put {lq(job.src)} -o {lq(target)}"
    notify()

    last = [0.0, time.monotonic()]

    async def tick() -> None:
        if job.direction == DOWN:
            done = await asyncio.to_thread(_local_size, target)
        else:
            done = await conn.fs.size(target) or 0
        now = time.monotonic()
        if now - last[1] >= 1:
            job.rate = max(0.0, (done - last[0]) / (now - last[1]))
            last[0], last[1] = done, now
        job.cur_bytes = float(min(done, job.size)) if job.size else float(done)
        notify()

    # Asking the server for a directory's size walks it, so poll trees less often.
    interval = 2.0 if job.is_dir and job.direction == UP else 0.5
    await run_lftp_batch(conn.fs, [cmd], tick, interval)


# -- verification ---------------------------------------------------------------


async def verify_job(job: Job, notify: Notify, log: fdt.LogFn) -> None:
    """sha256-check every file of a finished job. Raises if any file differs."""
    src_parent = posixpath.dirname(job.src.rstrip("/")) or "/"
    local_parent, remote_parent = (src_parent, job.dest_dir) if job.direction == UP else (job.dest_dir, src_parent)
    job.state, job.rate, job.detail = State.VERIFYING, 0, f"{len(job.files)} file(s)"
    notify()
    try:
        bad = await verify_files(job.conn.info, job.conn.cfg, local_parent, remote_parent, job.files)
    except VerifyUnavailable as e:
        log("warn", f"#{job.id} {job.name}: not verified: {e}")
        job.verified, job.detail = None, ""
        return
    job.detail = ""
    if bad:
        job.verified = False
        for rel in bad[:5]:
            log("error", f"#{job.id} sha256 mismatch: {rel}")
        if len(bad) > 5:
            log("error", f"#{job.id} ... and {len(bad) - 5} more")
        raise RuntimeError(f"sha256 mismatch in {len(bad)} of {len(job.files)} file(s)")
    job.verified = True


async def remove_source(job: Job, log: fdt.LogFn) -> None:
    """For a move: delete what was sent, but only after a fully successful copy."""
    if job.verify and not job.verified:
        log("warn", f"#{job.id} {job.name}: source kept, because the copy could not be verified")
        return
    if job.direction == UP:
        def rm() -> None:
            if os.path.isdir(job.src) and not os.path.islink(job.src):
                shutil.rmtree(job.src)
            else:
                os.unlink(job.src)

        await asyncio.to_thread(rm)
    else:
        await job.conn.fs.remove(job.src, job.is_dir)


# -- formatting ---------------------------------------------------------------


def human_size(n: float) -> str:
    for unit in ("B", "K", "M", "G", "T"):
        if abs(n) < 1024 or unit == "T":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}T"


def human_rate(bps: float) -> str:
    return f"{human_size(bps)}/s" if bps > 0 else ""
