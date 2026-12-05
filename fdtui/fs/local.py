"""Local filesystem backend."""

from __future__ import annotations

import asyncio
import os
import shutil
import stat
import time
from pathlib import Path

from . import Entry, WalkItem


def _fmt_time(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def _list(path: str) -> list[Entry]:
    out: list[Entry] = []
    with os.scandir(path) as it:
        for de in it:
            try:
                lst = de.stat(follow_symlinks=False)
                is_link = stat.S_ISLNK(lst.st_mode)
                st = de.stat() if is_link else lst
            except FileNotFoundError:
                # Dangling symlink.
                st = lst
            except OSError:
                continue
            out.append(
                Entry(
                    name=de.name,
                    is_dir=stat.S_ISDIR(st.st_mode),
                    size=st.st_size,
                    mtime=_fmt_time(st.st_mtime),
                    perms=stat.filemode(st.st_mode),
                    is_link=is_link,
                    link_target=os.readlink(de.path) if is_link else None,
                )
            )
    return out


def walk_tree(root: str) -> list[WalkItem]:
    """Every directory and file under ``root`` (inclusive), relative to root's parent."""
    root = os.path.normpath(root)
    base = os.path.dirname(root)
    items: list[WalkItem] = []

    def onerror(e: OSError) -> None:
        raise e

    for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
        dirnames.sort()
        items.append(WalkItem(os.path.relpath(dirpath, base), True, 0))
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            try:
                size = os.stat(full).st_size
            except OSError:
                size = 0
            items.append(WalkItem(os.path.relpath(full, base), False, size))
    return items


class LocalFS:
    label = "Local"

    async def home(self) -> str:
        return os.getcwd()

    async def list(self, path: str) -> list[Entry]:
        return await asyncio.to_thread(_list, path)

    async def walk(self, path: str) -> list[WalkItem]:
        return await asyncio.to_thread(walk_tree, path)

    async def mkdir(self, path: str) -> None:
        await asyncio.to_thread(os.makedirs, path)

    async def remove(self, path: str, is_dir: bool) -> None:
        def rm() -> None:
            p = Path(path)
            if is_dir and not p.is_symlink():
                shutil.rmtree(p)
            else:
                p.unlink()

        await asyncio.to_thread(rm)

    async def rename(self, src: str, dst: str) -> None:
        await asyncio.to_thread(os.rename, src, dst)
