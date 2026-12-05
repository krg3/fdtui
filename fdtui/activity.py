"""The activity log: one entry per finished transfer job, optionally kept in history.log.

history.log is tab-separated, one transfer per line, newest last:

    start  end  seconds  direction  action  method  server  source  destination  bytes  verified  result  error

Times are local ISO-8601. ``verified`` is yes, no, failed or - (not requested).
Tabs, newlines and backslashes inside fields are escaped as \\t, \\n and \\\\.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import datetime
from pathlib import Path

HEADER = "# fdtui transfer history: " + "\t".join(
    ["start", "end", "seconds", "direction", "action", "method", "server", "source", "destination",
     "bytes", "verified", "result", "error"])


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n")


def _unesc(s: str) -> str:
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            out.append({"t": "\t", "n": "\n", "\\": "\\"}.get(s[i + 1], s[i + 1]))
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


@dataclass
class Activity:
    start: datetime
    end: datetime
    direction: str  # "up" or "down"
    action: str  # "copy" or "move"
    method: str  # "fdt", "sftp", ...
    server: str  # URL without password or path
    source: str
    destination: str  # directory the item was copied into
    size: int
    verified: str  # "yes", "no", "failed", "-"
    result: str  # "ok", "failed", "stopped"
    error: str = ""

    @property
    def name(self) -> str:
        return self.source.rstrip("/").rsplit("/", 1)[-1] or self.source

    @property
    def seconds(self) -> float:
        return max(0.0, (self.end - self.start).total_seconds())

    @property
    def avg_rate(self) -> float:
        """Bytes per second over the whole job, start-up included."""
        return self.size / self.seconds if self.seconds > 0 and self.result == "ok" else 0.0

    def to_line(self) -> str:
        vals = [self.start.isoformat(timespec="seconds"), self.end.isoformat(timespec="seconds"),
                f"{self.seconds:.1f}", self.direction, self.action, self.method, self.server, self.source,
                self.destination, str(self.size), self.verified, self.result, self.error]
        return "\t".join(_esc(v) for v in vals)

    @classmethod
    def from_line(cls, line: str) -> Activity | None:
        parts = [_unesc(p) for p in line.rstrip("\n").split("\t")]
        if len(parts) < 12 or line.startswith("#"):
            return None
        try:
            return cls(
                start=datetime.fromisoformat(parts[0]), end=datetime.fromisoformat(parts[1]),
                direction=parts[3], action=parts[4], method=parts[5], server=parts[6], source=parts[7],
                destination=parts[8], size=int(parts[9]), verified=parts[10], result=parts[11],
                error=parts[12] if len(parts) > 12 else "",
            )
        except ValueError:
            return None


ACTIVITY_FIELDS = [f.name for f in fields(Activity)]


class ActivityLog:
    """In-memory list of activities, newest last, mirrored to ``path`` when enabled."""

    def __init__(self, path: Path, enabled: bool, keep: int = 2000):
        self.path = path
        self.enabled = enabled
        self.keep = keep
        self.items: list[Activity] = []
        if enabled:
            self.items = self.load()

    def load(self) -> list[Activity]:
        try:
            with self.path.open(encoding="utf-8", errors="replace") as f:
                items = [a for a in map(Activity.from_line, f) if a]
        except OSError:
            return []
        return items[-self.keep:]

    def add(self, a: Activity) -> None:
        self.items = self.items[-(self.keep - 1):] + [a]
        if not self.enabled:
            return
        try:
            new = not self.path.exists()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                if new:
                    f.write(HEADER + "\n")
                f.write(a.to_line() + "\n")
        except OSError:
            pass
