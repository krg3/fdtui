"""Filesystem backends shown in the panels: local disk and remote (via lftp)."""

from __future__ import annotations

import posixpath
from dataclasses import dataclass
from typing import Protocol


@dataclass
class Entry:
    name: str
    is_dir: bool
    size: int
    mtime: str  # already formatted for display, "YYYY-MM-DD HH:MM"
    perms: str = ""
    is_link: bool = False
    link_target: str | None = None


@dataclass
class WalkItem:
    """A file or directory under a tree being transferred."""

    rel: str  # path relative to the tree's parent directory, '/'-separated, e.g. "src/sub/a.txt"
    is_dir: bool
    size: int


class FileSystem(Protocol):
    label: str

    async def home(self) -> str: ...

    async def list(self, path: str) -> list[Entry]: ...

    async def walk(self, path: str) -> list[WalkItem]: ...

    async def mkdir(self, path: str) -> None: ...

    async def remove(self, path: str, is_dir: bool) -> None: ...

    async def rename(self, src: str, dst: str) -> None: ...


def join(base: str, name: str) -> str:
    return posixpath.normpath(posixpath.join(base, name))


def parent(path: str) -> str:
    return posixpath.dirname(path.rstrip("/")) or "/"


def sort_entries(entries: list[Entry]) -> list[Entry]:
    return sorted(entries, key=lambda e: (not e.is_dir, e.name.lower(), e.name))
