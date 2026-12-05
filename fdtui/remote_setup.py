"""Preparing an fdt:// server: make sure it has fdt.jar (uploading ours over sftp) and Java."""

from __future__ import annotations

import asyncio
import os
import posixpath
import shlex
from collections.abc import Callable

from .connection import Connection
from .fdt import ssh_base_args
from .fs.lftp import LftpError, lq, run_lftp_batch

ProgressFn = Callable[[int, int], None]  # (bytes sent, total)


def remote_jar_path(home: str, remote_jar: str) -> str:
    """Absolute remote path of the jar; relative paths and ~/ are under the login directory."""
    if remote_jar.startswith("~/"):
        remote_jar = remote_jar[2:]
    return remote_jar if remote_jar.startswith("/") else posixpath.join(home, remote_jar)


async def find_remote_jar(conn: Connection) -> tuple[str, bool]:
    """Returns (absolute remote jar path, whether it exists)."""
    home = await conn.fs.home()
    path = remote_jar_path(home, conn.cfg.fdt.remote_jar)
    return path, await conn.fs.exists(path)


async def upload_jar(conn: Connection, target: str, on_progress: ProgressFn) -> None:
    """Copy the local fdt.jar to ``target`` over sftp, reporting progress."""
    local = conn.cfg.fdt.jar_path
    total = local.stat().st_size
    await conn.fs.mkdir(posixpath.dirname(target))
    part = target + ".fdtui-part"
    on_progress(0, total)

    async def tick() -> None:
        sent = await conn.fs.size(part)
        on_progress(min(sent or 0, total), total)

    await run_lftp_batch(conn.fs, [f"put {lq(str(local))} -o {lq(part)}", f"mv {lq(part)} {lq(target)}"], tick)
    size = await conn.fs.size(target)
    if size != total:
        raise LftpError(f"uploaded fdt.jar has {size} bytes, expected {total}")
    on_progress(total, total)


async def remote_has_java(conn: Connection) -> bool | None:
    """True/False if we could check over ssh, None if we couldn't (e.g. no ssh access)."""
    try:
        args, env = ssh_base_args(conn.info, conn.cfg)
    except Exception:  # noqa: BLE001
        return None
    java = shlex.quote(conn.cfg.fdt.remote_java)
    try:
        proc = await asyncio.create_subprocess_exec(
            *args, f"command -v {java} >/dev/null 2>&1 && echo FDTUI_JAVA_OK",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True, env={**os.environ, **env})
        out, _ = await asyncio.wait_for(proc.communicate(), 30)
    except (OSError, asyncio.TimeoutError):
        return None
    if proc.returncode == 255:
        return None
    return b"FDTUI_JAVA_OK" in out
