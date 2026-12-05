"""Remote filesystem backend that drives one long-running lftp process.

Commands are written to lftp's stdin. Each command is followed by marker
echoes, so we know where its output ends and whether it failed. Commands
whose output we need are redirected to a temporary file, which keeps their
output separate from lftp's own messages on stdout.
"""

from __future__ import annotations

import asyncio
import itertools
import os
import posixpath
import re
import shlex
import shutil
import tempfile
from urllib.parse import unquote, urlsplit

from ..urls import ConnInfo
from . import Entry, WalkItem

MARK = "__FDTUI_7f3a__"
TIME_STYLE = "+%Y-%m-%d %H:%M"

# "<perms> ... <size> <YYYY-MM-DD HH:MM[:SS]> <name>"; anchored on our date format.
_LINE_RE = re.compile(r"^(\S+)\s.*?\s(\d+)\s(\d{4}-\d\d-\d\d \d\d:\d\d)(?::\d\d)? (.*)$")


class LftpError(Exception):
    pass


def lq(s: str) -> str:
    """Quote an argument for lftp's command parser."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def parse_cls_line(line: str) -> Entry | None:
    """Parse a line of ``cls -l -F --time-style='+%Y-%m-%d %H:%M'``."""
    m = _LINE_RE.match(line)
    if not m:
        return None
    perms, size, mtime, name = m.groups()
    kind = perms[0]
    is_dir = kind == "d"
    is_link = kind == "l"
    target = None
    if is_link:
        name, _, target = name.partition(" -> ")
        name = name.removesuffix("@")
        if target.endswith("/"):
            is_dir = True
            target = target[:-1]
    elif is_dir:
        name = name.removesuffix("/")
    elif kind == "s":
        name = name.removesuffix("=")
    elif kind == "p":
        name = name.removesuffix("|")
    if name in (".", "..", ""):
        return None
    return Entry(name=name, is_dir=is_dir, size=int(size), mtime=mtime, perms=perms,
                 is_link=is_link, link_target=target)


def parse_find_line(line: str) -> tuple[str, bool, bool, int] | None:
    """Parse a line of ``find -l``: returns (path, is_dir, is_link, size)."""
    m = _LINE_RE.match(line)
    if not m:
        return None
    perms, size, _mtime, path = m.groups()
    is_link = perms[0] == "l"
    if is_link:
        path = path.partition(" -> ")[0]
    is_dir = perms[0] == "d"
    return path.rstrip("/") or "/", is_dir, is_link, int(size)


def ssh_command(options: list[str]) -> str:
    """The ssh command line lftp should use for sftp/fish connections."""
    return shlex.join(["ssh", "-a", "-x", *options])


class LftpSession:
    """One lftp process connected to one server, used for browsing and file operations."""

    def __init__(self, conn: ConnInfo, ssh_options: list[str] | None = None, lftp_bin: str = "lftp",
                 timeout: float = 60.0):
        self.conn = conn
        self.ssh_options = ssh_options or []
        self.lftp_bin = lftp_bin
        self.timeout = timeout
        self.label = conn.display(with_path=False)
        self._proc: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._ids = itertools.count(1)
        self._tmpdir = tempfile.mkdtemp(prefix="fdtui-")
        self.skipped_links: list[str] = []

    # -- process management -------------------------------------------------

    def open_commands(self) -> list[str]:
        c = self.conn
        cmds = [
            "set cmd:interactive false",
            "set cmd:fail-exit false",
            "set cache:enable false",
            "set net:max-retries 2",
            "set net:timeout 20",
            "set net:reconnect-interval-base 3",
            f"set sftp:connect-program {lq(ssh_command(self.ssh_options))}",
            f"set fish:connect-program {lq(ssh_command(self.ssh_options))}",
        ]
        opts = []
        if c.user:
            # Always pass a password, even an empty one, so lftp never tries to prompt.
            opts.append(f"-u {lq(c.user + ',' + (c.password or ''))}")
        if c.port:
            opts.append(f"-p {c.port}")
        cmds.append(f"open {' '.join(opts)} {lq(c.browse_scheme + '://' + c.host)}".replace("  ", " "))
        return cmds

    async def connect(self) -> str:
        """Start lftp, log in, and return the initial directory."""
        self._proc = await asyncio.create_subprocess_exec(
            self.lftp_bin,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,  # no controlling tty: nothing may prompt on our screen
            env={**os.environ, "TERM": "dumb"},
        )
        assert self._proc.stdin
        for cmd in self.open_commands():
            self._proc.stdin.write((cmd + "\n").encode())
        # lftp connects lazily; listing the start directory forces the login.
        start = self.conn.path or await self.home()
        await self.list(start)
        return start

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc and proc.returncode is None:
            try:
                assert proc.stdin
                proc.stdin.write(b"exit kill\n")
                await proc.stdin.drain()
                proc.stdin.close()
                await asyncio.wait_for(proc.wait(), 3)
            except (Exception, asyncio.TimeoutError):
                proc.kill()
                await proc.wait()
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    async def _kill(self) -> None:
        if self._proc and self._proc.returncode is None:
            self._proc.kill()
            await self._proc.wait()

    # -- command execution --------------------------------------------------

    async def _exec(self, command: str, timeout: float | None = None) -> list[str]:
        """Run one lftp command line. Returns lftp's messages; raises LftpError on failure."""
        if not self.alive:
            raise LftpError("not connected")
        assert self._proc and self._proc.stdin and self._proc.stdout
        n = next(self._ids)
        err, end = f"{MARK}ERR{n}", f"{MARK}END{n}"
        self._proc.stdin.write(f"{command} || echo {err}\necho {end}\n".encode())
        await self._proc.stdin.drain()
        lines: list[str] = []
        failed = False

        async def read() -> None:
            nonlocal failed
            assert self._proc and self._proc.stdout
            while True:
                raw = await self._proc.stdout.readline()
                if not raw:
                    raise LftpError("lftp exited: " + (" ".join(lines[-3:]) or "connection lost"))
                line = raw.decode(errors="replace").rstrip("\r\n")
                if line == end:
                    return
                if line == err:
                    failed = True
                elif MARK not in line and line.strip():
                    lines.append(line)

        try:
            await asyncio.wait_for(read(), timeout or self.timeout)
        except asyncio.TimeoutError:
            await self._kill()
            raise LftpError(f"timed out running: {command.split()[0]}") from None
        if failed:
            msg = lines[-1] if lines else "command failed"
            # lftp prefixes errors with the command name, e.g. "cd: Access failed: ..."
            raise LftpError(msg)
        return lines

    async def _capture(self, command: str, timeout: float | None = None) -> list[str]:
        """Run a command with stdout redirected to a temp file and return its lines."""
        path = os.path.join(self._tmpdir, f"out{next(self._ids)}")
        try:
            await self._exec(f"{command} > {lq(path)}", timeout)
            with open(path, encoding="utf-8", errors="replace") as f:
                return f.read().splitlines()
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    # -- FileSystem interface -----------------------------------------------

    async def home(self) -> str:
        async with self._lock:
            out = await self._exec(f"cd {lq('~')} && pwd")
        url = next((l for l in reversed(out) if "://" in l), "")
        path = posixpath.normpath(unquote(urlsplit(url).path) or "/")
        return path if path.startswith("/") else "/" + path

    async def list(self, path: str) -> list[Entry]:
        async with self._lock:
            await self._exec(f"cd {lq(path)}")
            lines = await self._capture(f"cls -l -a -F --time-style={lq(TIME_STYLE)}")
        return [e for e in map(parse_cls_line, lines) if e]

    async def walk(self, path: str) -> list[WalkItem]:
        """All dirs and files under ``path``, relative to its parent. Symlinks are skipped."""
        root = path.rstrip("/") or "/"
        base = posixpath.dirname(root)
        async with self._lock:
            lines = await self._capture(f"find -l {lq(root)}", timeout=600)
        items: list[WalkItem] = []
        self.skipped_links = []
        for line in lines:
            parsed = parse_find_line(line)
            if not parsed:
                continue
            p, is_dir, is_link, size = parsed
            if is_link:
                self.skipped_links.append(p)
                continue
            items.append(WalkItem(posixpath.relpath(p, base), is_dir, 0 if is_dir else size))
        return items

    async def mkdir(self, path: str) -> None:
        async with self._lock:
            await self._exec(f"mkdir -p {lq(path)}")

    async def remove(self, path: str, is_dir: bool) -> None:
        async with self._lock:
            await self._exec(f"rm -r {lq(path)}" if is_dir else f"rm {lq(path)}", timeout=600)

    async def rename(self, src: str, dst: str) -> None:
        async with self._lock:
            await self._exec(f"mv {lq(src)} {lq(dst)}")

    async def size(self, path: str) -> int | None:
        """Total bytes under ``path`` (a file or a directory), or None if it doesn't exist."""
        async with self._lock:
            try:
                lines = await self._capture(f"du -bs {lq(path)}", timeout=120)
            except LftpError:
                return None
        for line in lines:
            first = line.split("\t", 1)[0].strip()
            if first.isdigit():
                return int(first)
        return None

    async def exists(self, path: str) -> bool:
        async with self._lock:
            try:
                lines = await self._capture(f"cls -d {lq(path)}")
            except LftpError:
                return False
        return bool(lines)

    async def get_file(self, remote: str, local: str) -> None:
        async with self._lock:
            await self._exec(f"get {lq(remote)} -o {lq(local)}", timeout=600)

    async def put_file(self, local: str, remote: str) -> None:
        """Upload via a temporary name, so the remote file is never left half-written.

        SFTP's rename won't replace an existing file, so the old one is removed
        just before the rename.
        """
        part = remote + ".fdtui-part"
        async with self._lock:
            await self._exec(f"put {lq(local)} -o {lq(part)}", timeout=600)
            try:
                await self._exec(f"rm -f {lq(remote)}")
            except LftpError:
                pass
            await self._exec(f"mv {lq(part)} {lq(remote)}")


async def run_lftp_batch(session: LftpSession, commands: list[str], on_tick=None, interval: float = 0.5) -> None:
    """Run ``commands`` in a separate lftp process logged in like ``session``.

    Used for transfers, so the browsing session stays responsive. ``on_tick`` (an
    async callable) is awaited about every ``interval`` seconds while it runs, e.g.
    to poll progress. Raises LftpError if a command fails. Cancelling kills lftp.
    """
    script = session.open_commands() + [f"{c} || exit 1" for c in commands] + ["exit 0"]
    proc = await asyncio.create_subprocess_exec(
        session.lftp_bin, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT, start_new_session=True, env={**os.environ, "TERM": "dumb"},
    )
    assert proc.stdin and proc.stdout
    proc.stdin.write(("\n".join(script) + "\n").encode())
    await proc.stdin.drain()
    proc.stdin.close()
    output: list[str] = []

    async def read() -> None:
        assert proc.stdout
        async for raw in proc.stdout:
            line = raw.decode(errors="replace").strip()
            if line:
                output.append(line)

    reader = asyncio.create_task(read())
    try:
        while proc.returncode is None:
            try:
                await asyncio.wait_for(asyncio.shield(proc.wait()), interval)
            except asyncio.TimeoutError:
                pass
            if on_tick and proc.returncode is None:
                await on_tick()
        await reader
    except BaseException:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        reader.cancel()
        raise
    if proc.returncode != 0:
        raise LftpError(output[-1] if output else f"lftp exited with code {proc.returncode}")
