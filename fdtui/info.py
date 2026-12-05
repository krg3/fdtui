"""Directory information (I): number of files and directories, total size, disk usage."""

from __future__ import annotations

import asyncio
import os
import shlex
from dataclasses import dataclass, field

from .config import Config
from .fdt import ssh_base_args
from .fs import FileSystem
from .urls import ConnInfo


@dataclass
class TreeInfo:
    files: int = 0
    dirs: int = 0  # not counting the directory itself
    links: int = 0
    size: int = 0  # apparent size of all files, in bytes
    disk: int | None = None  # disk usage in bytes, as `du -s` reports it; None if unknown
    errors: list[str] = field(default_factory=list)


def local_tree_info(root: str) -> TreeInfo:
    """Walk ``root`` without following symlinks. Hard-linked files count once towards disk usage, like du."""
    info = TreeInfo(disk=0)
    seen: set[tuple[int, int]] = set()

    def account(st: os.stat_result) -> None:
        key = (st.st_dev, st.st_ino)
        if key not in seen:
            seen.add(key)
            info.disk = (info.disk or 0) + getattr(st, "st_blocks", 0) * 512

    try:
        account(os.lstat(root))
    except OSError as e:
        info.errors.append(str(e))
        return info
    for dirpath, dirnames, filenames in os.walk(root, onerror=lambda e: info.errors.append(str(e))):
        for name in dirnames + filenames:
            try:
                st = os.lstat(os.path.join(dirpath, name))
            except OSError as e:
                info.errors.append(str(e))
                continue
            account(st)
            if os.path.islink(os.path.join(dirpath, name)):
                info.links += 1
            elif name in dirnames:
                info.dirs += 1
            else:
                info.files += 1
                info.size += st.st_size
        # os.walk doesn't descend into symlinked dirs (followlinks=False), but lists them in dirnames
    return info


# Runs on the server with the directory as $1. Portable (GNU and BSD): "ls -ln" field 5 is the size.
REMOTE_SCRIPT = r"""
d=$1
[ -d "$d" ] || { echo "FDTUI_ERR not a directory: $d"; exit 0; }
find "$d" ! -path "$d" -type d 2>/dev/null | wc -l | sed 's/^ */FDTUI_DIRS /'
find "$d" -type l 2>/dev/null | wc -l | sed 's/^ */FDTUI_LINKS /'
find "$d" -type f -exec ls -ln {} + 2>/dev/null | awk '{n++; s+=$5} END {printf "FDTUI_FILES %d %.0f\n", n, s}'
du -sk "$d" 2>/dev/null | awk '{print "FDTUI_DU " $1}'
echo FDTUI_DONE
"""


def parse_remote_info(out: str) -> TreeInfo:
    info = TreeInfo()
    done = False
    for line in out.splitlines():
        key, _, rest = line.partition(" ")
        vals = rest.split()
        try:
            if key == "FDTUI_DIRS":
                info.dirs = int(vals[0])
            elif key == "FDTUI_LINKS":
                info.links = int(vals[0])
            elif key == "FDTUI_FILES":
                info.files, info.size = int(vals[0]), int(float(vals[1]))
            elif key == "FDTUI_DU":
                info.disk = int(vals[0]) * 1024
            elif key == "FDTUI_ERR":
                info.errors.append(rest)
            elif key == "FDTUI_DONE":
                done = True
        except (IndexError, ValueError):
            continue
    if not done and not info.errors:
        info.errors.append("the server did not report results")
    return info


async def remote_tree_info_ssh(conn: ConnInfo, cfg: Config, path: str) -> TreeInfo:
    """Count on the server itself over ssh (fast). Raises OSError/FdtError if ssh can't be used."""
    args, env = ssh_base_args(conn, cfg)
    cmd = f"sh -c {shlex.quote(REMOTE_SCRIPT)} fdtui-info {shlex.quote(path)}"
    proc = await asyncio.create_subprocess_exec(
        *args, cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, start_new_session=True, env={**os.environ, **env})
    try:
        out, err = await proc.communicate()
    except asyncio.CancelledError:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        raise
    if proc.returncode == 255:
        raise OSError(err.decode(errors="replace").strip().splitlines()[-1:] or "ssh failed")
    return parse_remote_info(out.decode(errors="replace"))


async def fs_tree_info(fs: FileSystem, path: str) -> TreeInfo:
    """Count by listing through the file system (lftp), for servers without ssh."""
    items = await fs.walk(path)
    info = TreeInfo()
    for it in items[1:] if items and items[0].is_dir else items:
        if it.is_dir:
            info.dirs += 1
        else:
            info.files += 1
            info.size += it.size
    info.links = len(getattr(fs, "skipped_links", []))
    return info
