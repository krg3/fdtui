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

# Job priorities: higher runs sooner. URGENT pauses whatever is running and goes first.
PRIORITY_MIN, PRIORITY_DEFAULT, PRIORITY_MAX = 1, 3, 5
THREADS_MIN, THREADS_DEFAULT, THREADS_MAX = 1, 2, 16  # lftp pget -n for sftp:// downloads
URGENT = PRIORITY_MAX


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
    priority: int = PRIORITY_DEFAULT
    resume: bool = False  # a partial copy may exist (stopped or paused): continue it
    removing: bool = False  # deleting the source of a move: must not be interrupted
    threads: int = 1  # pget connections per file (sftp:// downloads), set when the job starts

    @property
    def pending(self) -> bool:
        return self.state in (State.QUEUED, State.STOPPED)

    @property
    def preemptible(self) -> bool:
        """Can be paused for an urgent job: while transferring, not verifying or deleting."""
        return self.state == State.RUNNING and not self.removing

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
    """Jobs run one at a time, highest priority first; equal priorities in the order added.

    ``jobs`` is kept in display order: finished jobs, then the running one, then the
    pending ones in the order they will run.
    """

    def __init__(self, notify: Notify, log: fdt.LogFn, on_finished: Callable[[Job], None] | None = None):
        self.notify = notify
        self.log = log
        self.on_finished = on_finished  # called when a job ends: done, failed or stopped
        self.jobs: list[Job] = []
        self.current: Job | None = None
        self._ids = itertools.count(1)
        self._task: asyncio.Task | None = None
        self._job_task: asyncio.Task | None = None
        self._stopping = False  # set by stop(): the loop finishes instead of starting another job
        self._preempt_for: Job | None = None  # set while pausing the current job for an urgent one
        self.sftp_threads = THREADS_DEFAULT  # pget threads for sftp:// downloads (F11/F12)

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def _sort(self) -> None:
        def key(j: Job) -> tuple[int, int]:
            if j is self.current:
                return (1, 0)
            if j.pending:
                return (2, -j.priority)
            return (0, 0)

        self.jobs.sort(key=key)  # stable: equal keys keep the order they were added in

    def next_job(self) -> Job | None:
        self._sort()
        return next((j for j in self.jobs if j.pending), None)

    def add(self, direction: str, src: str, dest_dir: str, name: str, is_dir: bool, size: int,
            conn: Connection, verify: bool = False, action: str = COPY, priority: int = PRIORITY_DEFAULT) -> Job:
        job = Job(next(self._ids), direction, name, src, dest_dir, is_dir, conn, size=0 if is_dir else size,
                  verify=verify, action=action, priority=priority)
        self.jobs.append(job)
        self._sort()
        self.notify()
        return job

    def start(self) -> bool:
        if self.running:
            return False
        if not any(j.pending for j in self.jobs):
            return False
        self._task = asyncio.create_task(self._loop())
        self.notify()
        return True

    async def stop(self) -> None:
        """Stop the queue, aborting the running transfer. Finished directories are kept.
        A move that is already deleting its source finishes that first.

        The queue counts as running until its loop has really ended (an FDT job can take
        a few seconds to shut down), so it can't be started again alongside it."""
        task = self._task
        if task and not task.done():
            self._stopping = True
            try:
                jt = self._job_task
                if self.current is not None and self.current.removing and jt is not None and not jt.done():
                    self.log("info", f"#{self.current.id} finishing removal of the source before stopping")
                    await asyncio.wait({jt})
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            finally:
                self._stopping = False
        if self._task is task:
            self._task = None
        self.notify()

    def set_priority(self, job: Job, priority: int) -> str:
        """Change a job's priority (clamped to 1..5). Setting 5 on a pending job pauses
        the running job, unless that is urgent too or can't be interrupted, and starts
        the queue if it was stopped. Returns a note for the message log."""
        priority = max(PRIORITY_MIN, min(PRIORITY_MAX, priority))
        if priority == job.priority:
            return ""
        job.priority = priority
        self._sort()
        note = f"#{job.id} {job.name}: priority {priority}"
        if priority == URGENT and job.pending:
            cur = self.current
            if self.running and cur is not None and cur is not job:
                if cur.priority < URGENT and cur.preemptible and self._job_task and not self._job_task.done():
                    self._preempt_for = job
                    self._job_task.cancel()
                    note += f"; pausing #{cur.id} {cur.name} to start it now"
                else:
                    note += "; it runs next"
            elif not self.running:
                self.start()
                note += "; queue started"
        self.notify()
        return note

    def remove(self, job: Job) -> bool:
        if job is self.current:
            return False
        self.jobs.remove(job)
        self.notify()
        return True

    def requeue(self, job: Job) -> None:
        if job.state in (State.FAILED, State.STOPPED, State.DONE):
            if job.state == State.DONE:
                job.done_batches.clear()
                job.done_bytes = 0
                job.resume = False
            job.state, job.error, job.verified = State.QUEUED, "", None
            self._sort()
            self.notify()

    def clear_finished(self) -> None:
        self.jobs = [j for j in self.jobs if j.state not in (State.DONE,)]
        self.notify()

    def drop_connection(self, conn: Connection) -> None:
        """Forget queued jobs for a connection that is going away."""
        self.jobs = [j for j in self.jobs if j.conn is not conn or j.state == State.DONE]
        self.notify()

    async def _loop(self) -> None:
        # Textual runs new tasks eagerly: this starts inside start()'s create_task(),
        # before self._task is assigned, so nothing here may depend on self._task.
        jt: asyncio.Task | None = None
        try:
            while not self._stopping:
                job = self.next_job()
                if job is None:
                    self.log("info", "Transfer queue finished")
                    break
                jt = self._job_task = asyncio.create_task(self._run(job))
                try:
                    await jt
                except asyncio.CancelledError:
                    if self._preempt_for is not None and not self._stopping:
                        self._preempt_for = None  # only the job was cancelled: go on with the urgent one
                        continue
                    raise
        finally:
            if jt is not None and not jt.done():
                jt.cancel()
            if self._job_task is jt:
                self._job_task = None
            self._preempt_for = None
            self.current = None
            if self._task is asyncio.current_task():
                self._task = None
            self._sort()
            self.notify()

    async def _run(self, job: Job) -> None:
        self.current = job
        self._sort()
        job.state, job.error, job.rate, job.removing = State.RUNNING, "", 0, False
        job.started = time.monotonic()
        job.started_at, job.ended_at = datetime.now(), None
        arrow = "→" if job.direction == UP else "←"
        job.threads = self.sftp_threads if job.method == "sftp" and job.direction == DOWN else 1
        how = f" ({job.threads} threads)" if job.threads > 1 else ""
        self.log("info", f"#{job.id} {arrow} {job.name} via {job.method}{how}")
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
                job.removing, job.detail = True, "removing source"
                self.notify()
                try:
                    await asyncio.shield(remove_source(job, self.log))
                except Exception as e:  # noqa: BLE001
                    raise RuntimeError(f"copied, but removing the source failed: {e}") from e
        except asyncio.CancelledError:
            job.rate, job.cur_bytes, job.resume, job.removing = 0, 0, True, False
            job.ended_at = datetime.now()
            self.current = None
            urgent = self._preempt_for
            if urgent is not None:
                job.state = State.QUEUED  # paused, not stopped: it continues after the urgent job
                self.log("warn", f"#{job.id} {job.name} paused for priority-5 job #{urgent.id} {urgent.name}")
            else:
                job.state = State.STOPPED
                self.log("warn", f"#{job.id} {job.name} stopped")
                self._finished(job)
            self._sort()
            raise
        except Exception as e:  # noqa: BLE001 - any failure fails the job, the queue goes on
            job.state, job.error, job.rate, job.cur_bytes = State.FAILED, str(e), 0, 0
            self.log("error", f"#{job.id} {job.name} failed: {e}")
        else:
            job.state, job.rate, job.cur_bytes, job.resume = State.DONE, 0, 0, False
            job.done_bytes = max(job.done_bytes, job.size)
            secs = time.monotonic() - (job.started or time.monotonic())
            note = ", sha256 verified" if job.verified else ""
            note += ", source removed" if job.action == MOVE else ""
            self.log("ok", f"#{job.id} {job.name} done ({human_size(job.size)} in {secs:.0f}s{note})")
        job.ended_at = datetime.now()
        job.removing = False
        self.current = None
        self._sort()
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


def _arrived(batch: fdt.Batch, since: float) -> tuple[int, int]:
    """Files of a download batch that are complete on local disk: (count, bytes).

    FDT writes each file under its base name in the batch's destination directory.
    A file counts once it has its full size and was written after ``since`` (by
    ctime, which a copy can't set), so older files of the same name don't count.
    """
    n = got = 0
    for src, size in zip(batch.sources, batch.sizes):
        try:
            st = os.stat(os.path.join(batch.dest_dir, posixpath.basename(src)))
        except OSError:
            continue
        if st.st_size == size and st.st_ctime >= since:
            n += 1
            got += size
    return n, got


async def run_fdt_job(job: Job, notify: Notify, log: fdt.LogFn) -> None:
    conn = job.conn
    assert conn.fdt_server

    def phase(text: str) -> None:
        job.detail = text
        notify()

    phase("starting FDT server")
    await conn.fdt_server.start()

    if job.is_dir:
        phase("listing files")
    items = await _walk(job)
    skipped = job.detail if job.detail.startswith("skipped") else ""
    job.files = [i.rel for i in items if not i.is_dir]
    src_parent = posixpath.dirname(job.src.rstrip("/")) or "/"
    batches, dirs = fdt.plan_batches(items, src_parent, job.dest_dir)
    job.size = sum(b.size for b in batches)
    if skipped:
        log("warn", f"#{job.id} {skipped}")
    if job.is_dir:
        runs = f", {len(batches)} directories (one FDT run each)" if len(batches) > 1 else ""
        log("info", f"#{job.id} {job.name}: {len(job.files)} file(s), {human_size(job.size)}{runs}")

    # FDT creates directories that receive files; create the empty ones ourselves.
    with_files = {b.dest_dir for b in batches}
    empty = [d for d in dirs if d not in with_files]
    if empty:
        phase("creating directories")
        if job.direction == UP:
            for d in empty:
                await conn.fs.mkdir(d)
        else:
            for d in empty:
                await asyncio.to_thread(os.makedirs, d, exist_ok=True)

    todo = [b for b in batches if b.key not in job.done_batches]
    job.done_bytes = sum(b.size for b in batches if b.key in job.done_batches)
    n_files = len(job.files)
    files_before = sum(len(b.sources) for b in batches if b.key in job.done_batches)
    pull = job.direction == DOWN
    for n, batch in enumerate(todo, 1):
        job.cur_bytes = 0
        where = f"dir {n}/{len(todo)}, " if len(todo) > 1 else ""
        arrived = [0, 0]  # files, bytes of this batch already on disk (downloads)
        seen_progress = [False]

        def show(where: str = where) -> None:
            if not seen_progress[0] and not arrived[0]:
                job.detail = f"{where}connecting"
            elif pull and n_files > 1:
                job.detail = f"{where}{files_before + arrived[0]}/{n_files} files"
            else:
                job.detail = where.rstrip(", ")
            notify()

        show()

        def on_progress(p: fdt.Progress, batch: fdt.Batch = batch) -> None:
            # FDT reports every second, with a percentage only after 20 s. Until then,
            # integrate the rate; for downloads, the files on disk are a better guide
            # (the integrated rate runs ahead of them), so rely on those instead.
            seen_progress[0] = True
            if p.percent is not None:
                est = batch.size * p.percent / 100
            else:
                est = arrived[1] if pull else job.cur_bytes + p.rate_bps
            job.cur_bytes = min(float(batch.size), max(est, arrived[1]))
            job.rate = p.rate_bps
            show()

        async def watch(batch: fdt.Batch = batch, since: float = time.time() - 1) -> None:
            # Count finished files on local disk; stat-ing thousands each second is
            # cheap, but space the polls out for very large batches.
            interval = max(1.0, len(batch.sources) / 5000)
            while True:
                await asyncio.sleep(interval)
                arrived[0], arrived[1] = await asyncio.to_thread(_arrived, batch, since)
                job.cur_bytes = min(float(batch.size), max(job.cur_bytes, arrived[1]))
                show()

        watcher = asyncio.create_task(watch()) if pull else None
        try:
            for attempt in range(1, STALL_ATTEMPTS + 1):
                try:
                    await conn.fdt_server.start()
                    await fdt.run_client(conn.cfg, conn.info.host, batch, pull, log, on_progress)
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
                    seen_progress[0] = False
                    show()
                except BaseException:
                    # Stopped by the user, or failed: start from a clean server next time.
                    await conn.fdt_server.stop()
                    raise
        finally:
            if watcher:
                watcher.cancel()
        job.done_batches.add(batch.key)
        job.done_bytes += batch.size
        job.cur_bytes = 0
        files_before += len(batch.sources)
        notify()
    job.detail = ""


# -- lftp jobs (sftp://, ftp://, ...) ----------------------------------------------


PGET_STATUS = ".lftp-pget-status"


def _file_bytes(path: str, allocated: bool) -> int:
    """Bytes written so far. pget writes its segments into one file at once, so the file has
    its full length almost from the start; with fallocate off, the allocated blocks show how
    much has really arrived."""
    st = os.stat(path)
    return min(st.st_size, st.st_blocks * 512) if allocated else st.st_size


def _local_size(path: str, allocated: bool = False) -> int:
    try:
        if os.path.isfile(path):
            return _file_bytes(path, allocated)
    except OSError:
        return 0
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for f in files:
            if f.endswith(PGET_STATUS):
                continue
            try:
                total += _file_bytes(os.path.join(dirpath, f), allocated)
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
    # After a stop or a pause, continue partial files instead of starting over.
    cont_mirror, cont_file = ("--continue ", "-c ") if job.resume else ("", "")
    cmds = []
    pget = job.direction == DOWN and job.threads > 1
    if pget:
        # Each file is fetched over job.threads connections. No preallocation, so the
        # allocated size of the target shows the progress (see _file_bytes). Files under
        # 32 MiB aren't split: their extra connections would often close before logging in,
        # and OpenSSH 9.8+ (PerSourcePenalties) then refuses this client for 15 s or more.
        cmds += ["set file:use-fallocate no", "set pget:min-chunk-size 16M"]
        cmd = (f"mirror {cont_mirror}--use-pget-n={job.threads} {lq(job.src)} {lq(target)}" if job.is_dir
               else f"pget -n {job.threads} {cont_file}{lq(job.src)} -o {lq(target)}")
    elif job.direction == DOWN:
        cmd = (f"mirror {cont_mirror}{lq(job.src)} {lq(target)}" if job.is_dir
               else f"get {cont_file}{lq(job.src)} -o {lq(target)}")
    else:
        cmd = (f"mirror -R {cont_mirror}{lq(job.src)} {lq(target)}" if job.is_dir
               else f"put {cont_file}{lq(job.src)} -o {lq(target)}")
    notify()

    last = [0.0, time.monotonic()]

    async def tick() -> None:
        if job.direction == DOWN:
            done = await asyncio.to_thread(_local_size, target, pget)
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
    await run_lftp_batch(conn.fs, [*cmds, cmd], tick, interval)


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


IEC_UNITS = ("B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB")


def human_size(n: float) -> str:
    """Size with an IEC binary prefix (1 KiB = 1024 B), at most 8 characters: "512 B", "12.3 MiB", "740 GiB"."""
    for unit in IEC_UNITS:
        if unit == "B" and abs(n) < 1024:
            return f"{n:.0f} B"
        if abs(round(n, 1)) < 100:
            return f"{n:.1f} {unit}"
        if abs(round(n)) < 1024 or unit == IEC_UNITS[-1]:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.0f} {IEC_UNITS[-1]}"  # not reached


def human_rate(bps: float) -> str:
    return f"{human_size(bps)}/s" if bps > 0 else ""
