"""Running FDT: a remote server started over ssh, and one local client process per batch.

FDT 0.27 drops directory structure on the receiving side (it keeps only each
file's base name), so a directory tree is sent as one FDT run per directory,
each with its own destination directory (-d). See ``plan_batches``.
"""

from __future__ import annotations

import asyncio
import os
import posixpath
import re
import shlex
import shutil
import tempfile
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from .config import Config
from .fs import WalkItem
from .urls import ConnInfo

# e.g. "Net Out: 120.902 Mb/s	Avg: 101.642 Mb/s 82.67% ( 04s )"
PROGRESS_RE = re.compile(
    r"Net (?:In|Out): ([\d.]+) ([KMGTP]?)b/s\s+Avg: ([\d.]+) ([KMGTP]?)b/s"
    r"(?: ([\d.]+)% \( ?([^)]*?) ?\))?"
)
_FACTORS = {"": 1, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12, "P": 1e15}
# Lines worth showing the user from FDT's verbose log.
_ERROR_RE = re.compile(r"\b(SEVERE|ERROR|Exception|No such file|not exist|denied|refused)\b", re.I)

LogFn = Callable[[str, str], None]  # (level, message)


class FdtError(Exception):
    pass


class FdtStalled(FdtError):
    pass


@dataclass
class Progress:
    rate_bps: float  # current rate, bytes per second
    avg_bps: float  # session average, bytes per second
    percent: float | None  # FDT only reports this after 20 s


def parse_progress(line: str) -> Progress | None:
    m = PROGRESS_RE.search(line)
    if not m:
        return None
    rate = float(m.group(1)) * _FACTORS[m.group(2)] / 8
    avg = float(m.group(3)) * _FACTORS[m.group(4)] / 8
    pct = float(m.group(5)) if m.group(5) else None
    return Progress(rate, avg, pct)


# -- batching ---------------------------------------------------------------


@dataclass
class Batch:
    """One FDT run: some files that all land in the same destination directory."""

    dest_dir: str
    sources: list[str]
    size: int
    key: str = field(default="")  # stable id, used to skip finished batches on resume
    sizes: list[int] = field(default_factory=list)  # size of each source, in the same order


def plan_batches(items: list[WalkItem], src_parent: str, dest_parent: str,
                 src_sep: str = "/") -> tuple[list[Batch], list[str]]:
    """Group a walked tree into per-directory batches.

    ``items`` are relative to ``src_parent``. Returns (batches, all destination
    directories), so callers can create empty directories that FDT won't.
    """
    by_dir: dict[str, list[WalkItem]] = {}
    dirs: list[str] = []
    for it in items:
        if it.is_dir:
            dirs.append(posixpath.join(dest_parent, it.rel))
        else:
            by_dir.setdefault(posixpath.dirname(it.rel), []).append(it)
    batches = []
    for rel_dir, files in by_dir.items():
        dest = posixpath.normpath(posixpath.join(dest_parent, rel_dir)) if rel_dir else dest_parent
        srcs = [src_parent.rstrip(src_sep) + src_sep + f.rel.replace("/", src_sep) for f in files]
        batches.append(Batch(dest, srcs, sum(f.size for f in files), key=rel_dir or ".",
                             sizes=[f.size for f in files]))
    return batches, dirs


# -- remote server ----------------------------------------------------------


def ssh_base_args(conn: ConnInfo, cfg: Config) -> tuple[list[str], dict[str, str]]:
    """ssh argv prefix (up to and including the host) and extra environment."""
    env: dict[str, str] = {}
    args: list[str] = []
    if conn.password:
        if not shutil.which("sshpass"):
            raise FdtError("Password login for fdt:// needs 'sshpass' to start the remote FDT server; "
                           "install it or use an ssh key")
        args += ["sshpass", "-e"]
        env["SSHPASS"] = conn.password
    args += ["ssh", "-a", "-x", "-T"]
    if not conn.password:
        args += ["-o", "BatchMode=yes"]
    if conn.port:
        args += ["-p", str(conn.port)]
    if conn.user:
        args += ["-l", conn.user]
    args += cfg.ssh_options
    args += ["--", conn.host]
    return args, env


def remote_server_script(cfg: Config) -> str:
    """Shell script run on the remote host.

    It starts FDT in standalone server mode, then waits on stdin; when the ssh
    session ends (we close stdin or ssh dies) it kills the server.
    """
    f = cfg.fdt
    java = shlex.quote(f.remote_java)
    jar = shlex.quote(f.remote_jar)
    restrict = ""
    if f.restrict_to_client:
        restrict = ('ip=${SSH_CLIENT%% *}; case "$ip" in *:*|"") allow= ;; '
                    '*) allow="-f $ip" ;; esac; ')
    return (
        f"{restrict}"
        f'if [ ! -f {jar} ]; then echo "FDTUI_ERROR: FDT jar not found on the server at {f.remote_jar} '
        f'(copy fdt.jar there, e.g. with F5 from ~/.config/fdtui/, or set remote_jar in fdtui.conf)"; exit 3; fi; '
        f"{java} -jar {jar} -p {f.port} -noupdates {'$allow' if restrict else ''} </dev/null 2>&1 & pid=$!; "
        "cat >/dev/null; kill $pid 2>/dev/null; wait $pid 2>/dev/null"
    )


class RemoteFdtServer:
    def __init__(self, conn: ConnInfo, cfg: Config, log: LogFn):
        self.conn = conn
        self.cfg = cfg
        self.log = log
        self._proc: asyncio.subprocess.Process | None = None
        self._reader: asyncio.Task | None = None
        self._ready = asyncio.Event()
        self._tail: deque[str] = deque(maxlen=20)

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def start(self, timeout: float = 45) -> None:
        if self.running and self._ready.is_set():
            return
        args, env = ssh_base_args(self.conn, self.cfg)
        script = remote_server_script(self.cfg)
        self.log("info", f"Starting FDT server on {self.conn.host}:{self.cfg.fdt.port} over ssh")
        self._ready.clear()
        self._proc = await asyncio.create_subprocess_exec(
            *args, "sh -c " + shlex.quote(script),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
            env={**os.environ, **env},
        )
        self._reader = asyncio.create_task(self._read())
        done, _ = await asyncio.wait(
            [asyncio.create_task(self._ready.wait()), self._reader],
            timeout=timeout, return_when=asyncio.FIRST_COMPLETED,
        )
        if self._ready.is_set():
            self.log("info", "Remote FDT server is listening")
            return
        await self.stop()
        detail = next((l for l in reversed(self._tail) if "FDTUI_ERROR" in l), None)
        detail = (detail or " | ".join(list(self._tail)[-3:]) or "no output").replace("FDTUI_ERROR: ", "")
        if not done:
            raise FdtError(f"Remote FDT server did not start within {timeout:.0f}s: {detail}")
        raise FdtError(f"Remote FDT server failed to start: {detail}")

    async def _read(self) -> None:
        assert self._proc and self._proc.stdout
        while True:
            raw = await self._proc.stdout.readline()
            if not raw:
                break
            line = raw.decode(errors="replace").rstrip()
            if not line:
                continue
            self._tail.append(line)
            if "start listening on port" in line:
                self._ready.set()
            elif "FDTUI_ERROR" in line or _ERROR_RE.search(line):
                self.log("error", f"[remote fdt] {line}")
        await self._proc.wait()
        if self._ready.is_set():
            self.log("info", "Remote FDT server stopped")

    async def stop(self) -> None:
        proc = self._proc
        if not proc:
            return
        if proc.returncode is None:
            try:
                assert proc.stdin
                proc.stdin.close()  # remote 'cat' sees EOF and kills the server
                await asyncio.wait_for(proc.wait(), 5)
            except (Exception, asyncio.TimeoutError):
                proc.kill()
                await proc.wait()
        if self._reader:
            try:
                await asyncio.wait_for(self._reader, 2)
            except (Exception, asyncio.TimeoutError):
                self._reader.cancel()
        self._proc = None
        self._ready.clear()


# -- client -----------------------------------------------------------------


def client_command(cfg: Config, host: str, batch: Batch, pull: bool, file_list: str) -> list[str]:
    f = cfg.fdt
    cmd = [f.java, "-jar", str(f.jar_path), "-c", host, "-p", str(f.port), "-P", str(f.streams),
           "-reportDelay", "1", "-noupdates"]
    if pull:
        cmd.append("-pull")
    return cmd + [*f.extra_args, "-d", batch.dest_dir, "-fl", file_list]


async def _terminate(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is None:
        proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), 5)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()


async def run_client(cfg: Config, host: str, batch: Batch, pull: bool, log: LogFn,
                     on_progress: Callable[[Progress], None], stall_timeout: float = 60) -> None:
    """Run one FDT client process for ``batch``. Raises FdtError on failure.

    Cancelling the task terminates the FDT process. With -reportDelay 1 FDT
    prints a progress line every second once a session runs, so a client with
    no progress line for ``stall_timeout`` seconds is considered hung and is
    killed (FdtStalled). Other log lines, e.g. keep-alives, don't count.
    """
    # Always pass files via -fl: FDT treats any positional argument containing
    # ':' as an scp-style host:path, and the list also avoids argv length limits.
    fd, tmp = tempfile.mkstemp(prefix="fdtui-fl-", text=True)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("\n".join(batch.sources) + "\n")
    cmd = client_command(cfg, host, batch, pull, tmp)
    tail: deque[str] = deque(maxlen=30)
    errors: list[str] = []
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT, start_new_session=True,
    )
    try:
        assert proc.stdout
        loop = asyncio.get_running_loop()
        deadline = loop.time() + stall_timeout
        while True:
            try:
                raw = await asyncio.wait_for(proc.stdout.readline(), max(0.1, deadline - loop.time()))
            except asyncio.TimeoutError:
                await _terminate(proc)
                raise FdtStalled(f"FDT stalled (no progress for {stall_timeout:.0f}s)") from None
            if not raw:
                break
            line = raw.decode(errors="replace").rstrip()
            if not line:
                continue
            tail.append(line)
            p = parse_progress(line)
            if p:
                deadline = loop.time() + stall_timeout
                on_progress(p)
            elif _ERROR_RE.search(line) and not line.startswith("WARNING: "):
                errors.append(line.split(" ", 4)[-1] if line[:2] == "20" else line)
        rc = await proc.wait()
    except asyncio.CancelledError:
        await _terminate(proc)
        raise
    finally:
        os.unlink(tmp)
    if rc != 0:
        detail = next((e for e in errors if "FileNotFound" in e or "No such" in e or "not exist" in e), None)
        detail = detail or (errors[0] if errors else (tail[-1] if tail else "no output"))
        raise FdtError(f"FDT exited with code {rc}: {detail}")
