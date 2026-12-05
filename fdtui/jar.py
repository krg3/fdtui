"""Fetching fdt.jar when it isn't installed locally."""

from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path

from .config import FDT_JAR_URL, Config
from .fdt import LogFn
from .fs.lftp import lq


def _looks_like_jar(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            return f.read(4) == b"PK\x03\x04" and path.stat().st_size > 1_000_000
    except OSError:
        return False


def download_commands(cfg: Config, url: str, dest: Path) -> list[list[str]]:
    """Downloaders to try in order: lftp, wget, curl (whichever are installed)."""
    cmds = []
    if shutil.which(cfg.lftp):
        cmds.append([cfg.lftp, "-c", f"set net:max-retries 3; set net:timeout 30; get {lq(url)} -o {lq(str(dest))}"])
    if shutil.which("wget"):
        cmds.append(["wget", "-q", "-O", str(dest), url])
    if shutil.which("curl"):
        cmds.append(["curl", "-fsSL", "-o", str(dest), url])
    return cmds


async def ensure_local_jar(cfg: Config, log: LogFn, url: str = FDT_JAR_URL) -> bool:
    """Make sure cfg.fdt.jar exists, downloading it if needed. Returns True if it is there."""
    path = cfg.fdt.jar_path
    if path.is_file():
        return True
    cmds = download_commands(cfg, url, path.with_name(path.name + ".part"))
    if not cmds:
        log("error", f"fdt.jar is missing and neither lftp, wget nor curl is installed to fetch it. "
                     f"Download {url} to {path}")
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    log("info", f"fdt.jar not found; downloading it to {path}")
    for cmd in cmds:
        tool = os.path.basename(cmd[0])
        try:
            part.unlink(missing_ok=True)
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT, start_new_session=True)
            out, _ = await asyncio.wait_for(proc.communicate(), 600)
        except (OSError, asyncio.TimeoutError) as e:
            log("warn", f"Downloading with {tool} failed: {e}")
            continue
        if proc.returncode == 0 and _looks_like_jar(part):
            os.replace(part, path)
            log("ok", f"Downloaded fdt.jar ({path.stat().st_size // 1_000_000} MB) with {tool}")
            return True
        last = out.decode(errors="replace").strip().splitlines()[-1:] if out else []
        log("warn", f"Downloading with {tool} failed{': ' + last[0] if last else ''}")
    part.unlink(missing_ok=True)
    log("error", f"Could not download fdt.jar. Fetch {url} and save it as {path}")
    return False
