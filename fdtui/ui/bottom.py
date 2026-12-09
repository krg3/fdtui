"""The bottom area: transfer queue, messages, and the function key bar."""

from __future__ import annotations

import time

from rich.text import Text
from textual.binding import Binding
from textual.containers import Horizontal
from textual.message import Message
from textual.widgets import DataTable, RichLog, Static

from ..activity import Activity, ActivityLog
from ..themes import Palette
from ..transfer import MOVE, UP, Job, State, TransferQueue, human_rate, human_size
from .panel import palette
from .search import matches


def state_style(p: Palette, state: State) -> str:
    return {
        State.QUEUED: p.panel_fg,
        State.RUNNING: f"bold {p.warn}",
        State.VERIFYING: f"bold {p.progress}",
        State.DONE: p.ok,
        State.FAILED: f"bold {p.error}",
        State.STOPPED: p.marked,
    }[state]


def progress_bar(p: Palette, pct: float | None, width: int = 8) -> Text:
    if pct is None:
        return Text("·" * width, style=p.progress_empty)
    filled = int(round(width * pct / 100))
    return Text.assemble(("█" * filled, p.progress), ("░" * (width - filled), p.progress_empty),
                         (f" {pct:3.0f}%", p.title_fg))


class ListKeys:
    """Home/End and "/" (search) for the tables in the bottom pane."""

    def action_cursor_first(self) -> None:
        if self.row_count:  # type: ignore[attr-defined]
            self.move_cursor(row=0, animate=False)  # type: ignore[attr-defined]

    def action_cursor_last(self) -> None:
        if self.row_count:  # type: ignore[attr-defined]
            self.move_cursor(row=self.row_count - 1, animate=False)  # type: ignore[attr-defined]

    def action_search(self) -> None:
        self.post_message(SearchRequested(self))  # type: ignore[arg-type]

    def action_clear_filter(self) -> None:
        if getattr(self, "filter", ""):
            self.post_message(SearchRequested(self, clear=True))  # type: ignore[arg-type]


class SearchRequested(Message):
    """"/" (or Escape, with clear=True) in a bottom table; the app shows the search bar."""

    def __init__(self, table: DataTable, clear: bool = False):
        super().__init__()
        self.table = table
        self.clear = clear


LIST_BINDINGS = [
    Binding("home", "cursor_first", "First", show=False),
    Binding("end", "cursor_last", "Last", show=False),
    Binding("ctrl+f,slash", "search", "Search", show=False),
    Binding("escape", "clear_filter", "Clear filter", show=False),
]


class TransferTable(ListKeys, DataTable):
    BINDINGS = LIST_BINDINGS + [
        Binding("delete,f8", "remove_job", "Remove", show=False),
        Binding("r", "retry_job", "Retry", show=False),
        Binding("c", "clear_done", "Clear finished", show=False),
        *[Binding(str(n), f"set_priority({n})", f"Priority {n}", show=False) for n in range(1, 6)],
    ]

    class JobAction(Message):
        def __init__(self, action: str, job_id: int | None, value: int = 0):
            super().__init__()
            self.action = action
            self.job_id = job_id
            self.value = value

    def action_set_priority(self, n: int) -> None:
        self.post_message(self.JobAction("priority", self._current_id(), n))

    def _current_id(self) -> int | None:
        if self.row_count == 0:
            return None
        key = self.coordinate_to_cell_key((self.cursor_row, 0)).row_key.value
        return int(key) if key and key.isdigit() else None

    def action_remove_job(self) -> None:
        self.post_message(self.JobAction("remove", self._current_id()))

    def action_retry_job(self) -> None:
        self.post_message(self.JobAction("retry", self._current_id()))

    def action_clear_done(self) -> None:
        self.post_message(self.JobAction("clear", None))


class TransferPane(TransferTable):
    """Shows the jobs of a TransferQueue."""

    COLUMNS = [("id", "#", 3), ("pri", "P", 1), ("dir", "", 1), ("name", "Name", None), ("size", "Size", 8),
               ("progress", "Progress", 13), ("rate", "Rate", 10), ("state", "Status", 24)]

    def __init__(self, queue: TransferQueue, **kw):
        super().__init__(cursor_type="row", show_row_labels=False, **kw)
        self.queue = queue
        self._shown: list = []
        self.filter = ""

    def on_mount(self) -> None:
        self._layout()

    def on_resize(self) -> None:
        self._layout()

    def _layout(self) -> None:
        """(Re)build columns so Name takes whatever width is left; in a narrow pane
        the Status column gives up space first (down to 6), so nothing scrolls sideways."""
        widths = {k: w for k, _, w in self.COLUMNS}
        avail = self.size.width - 1 - len(self.COLUMNS) * 2 * self.cell_padding
        rest = avail - sum(w for w in widths.values() if w)
        if rest < 8:
            widths["state"] = max(6, widths["state"] - (8 - rest))
            rest = avail - sum(w for w in widths.values() if w)
        widths["name"] = max(4, rest)
        self.clear(columns=True)
        for key, label, _ in self.COLUMNS:
            self.add_column(label, key=key, width=widths[key])
        self._shown = []
        self.sync()

    def _cells(self, job: Job) -> dict[str, Text | str]:
        p = palette(self)
        arrow = Text("↑", style=f"bold {p.link}") if job.direction == UP else Text("↓", style=f"bold {p.exec}")
        label = ("/" if job.is_dir else "") + job.name + (" (move)" if job.action == MOVE else "")
        name = Text(label, style=f"bold {p.dir}" if job.is_dir else p.panel_fg, no_wrap=True, overflow="ellipsis")
        size = human_size(job.size) if job.size else ("?" if job.is_dir else "0 B")
        state = job.state.value
        if job.state in (State.RUNNING, State.VERIFYING) and job.detail:
            state = f"{state} {job.detail}"
        elif job.state == State.DONE and job.verify:
            state = "Done, sha256 OK" if job.verified else "Done (not verified)"
        elif job.state == State.FAILED:
            state = f"Failed: {job.error}"
        elif job.state == State.QUEUED:
            state = f"Queued ({job.method})"
        pri_style = {5: f"bold {p.error}", 4: f"bold {p.warn}", 3: p.panel_fg}.get(job.priority, p.dim)
        return {
            "id": str(job.id),
            "pri": Text(str(job.priority), style=pri_style),
            "dir": arrow,
            "name": name,
            "size": Text(size, justify="right"),
            "progress": progress_bar(p, job.percent) if job.state != State.QUEUED else Text(""),
            "rate": Text(human_rate(job.rate), justify="right"),
            "state": Text(state, style=state_style(p, job.state), no_wrap=True, overflow="ellipsis"),
        }

    def visible_jobs(self) -> list[Job]:
        return [j for j in self.queue.jobs if matches(j.name, self.filter)]

    def sync(self) -> None:
        jobs = self.visible_jobs()
        ids = [j.id for j in jobs]
        if ids != self._shown:
            # Rebuild, keeping the cursor on the same job (the list re-sorts by priority).
            keep, row = self._current_id(), self.cursor_row
            self.clear()
            for job in jobs:
                c = self._cells(job)
                self.add_row(*(c[k] for k, _, _ in self.COLUMNS), key=str(job.id))
            self._shown = ids
            if self.row_count:
                target = ids.index(keep) if keep in ids else min(row, self.row_count - 1)
                self.move_cursor(row=target, animate=False)
        else:
            for job in jobs:
                for k, v in self._cells(job).items():
                    self.update_cell(str(job.id), k, v)

    def title(self) -> str:
        q = self.queue
        n_done = sum(1 for j in q.jobs if j.state == State.DONE)
        status = "running" if q.running else "stopped"
        shown = f", /{self.filter}: {len(self._shown)} shown" if self.filter else ""
        return f" Transfers: {n_done}/{len(q.jobs)} done, queue {status}{shown} "


def fmt_duration(seconds: float) -> str:
    s = int(round(seconds))
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m{s % 60:02d}s"
    return f"{s // 3600}h{s % 3600 // 60:02d}m"


class ActivityPane(ListKeys, DataTable):
    """History of finished transfers, newest first."""

    # No cell padding (to fit more in); widths include one column of spacing.
    COLUMNS = [("dir", "", 2), ("name", "Name", None), ("size", "Size", 9), ("start", " Started", 12),
               ("end", " Ended", 12), ("dur", "   Took", 7), ("rate", "   Avg rate", 11),
               ("verified", " Verified", 9), ("result", " Result", 8)]

    BINDINGS = LIST_BINDINGS

    def __init__(self, log: ActivityLog, **kw):
        super().__init__(cursor_type="row", show_row_labels=False, cell_padding=0, **kw)
        self.activity = log
        self._count = -1
        self.filter = ""
        self._rows: list[Activity] = []

    def on_mount(self) -> None:
        self._layout()

    def on_resize(self) -> None:
        self._layout()

    def _layout(self) -> None:
        fixed = sum(w for _, _, w in self.COLUMNS if w) + len(self.COLUMNS) * 2 * self.cell_padding
        name_w = max(8, self.size.width - fixed - 1)
        self.clear(columns=True)
        for key, label, width in self.COLUMNS:
            self.add_column(label, key=key, width=width or name_w)
        self._count = -1
        self.sync()

    def _cells(self, a: Activity) -> list:
        p = palette(self)
        arrow = Text("↑", style=f"bold {p.link}") if a.direction == UP else Text("↓", style=f"bold {p.exec}")
        name = a.name + (" (move)" if a.action == MOVE else "")
        verified = {"yes": ("yes", p.ok), "failed": ("FAILED", f"bold {p.error}"), "no": ("no", p.warn)}.get(
            a.verified, ("-", p.dim))
        result = {"ok": ("ok", p.ok), "failed": ("failed", f"bold {p.error}")}.get(a.result, (a.result, p.marked))
        return [
            arrow,
            Text(name, style=p.panel_fg, no_wrap=True, overflow="ellipsis"),
            Text(human_size(a.size), justify="right"),
            " " + a.start.strftime("%m-%d %H:%M"),
            " " + a.end.strftime("%m-%d %H:%M"),
            Text(fmt_duration(a.seconds), justify="right"),
            Text(human_rate(a.avg_rate), justify="right"),
            Text(" " + verified[0], style=verified[1]),
            Text(" " + result[0], style=result[1]),
        ]

    def sync(self, force: bool = False) -> None:
        if not force and len(self.activity.items) == self._count:
            return
        self.clear()
        self._rows = [a for a in reversed(self.activity.items) if matches(a.name, self.filter)]
        for i, a in enumerate(self._rows):
            self.add_row(*self._cells(a), key=str(i))
        self._count = len(self.activity.items)

    def current(self) -> Activity | None:
        if self.row_count == 0:
            return None
        return self._rows[self.cursor_row]

    def title(self) -> str:
        where = "history.log" if self.activity.enabled else "this session only; history is off"
        shown = f", /{self.filter}: {len(self._rows)} shown" if self.filter else ""
        return f" Activity: {len(self.activity.items)} transfers ({where}){shown} "


class MessageLog(RichLog):
    MAX = 2000

    def __init__(self, **kw):
        super().__init__(wrap=True, markup=False, max_lines=self.MAX, min_width=20, **kw)
        self._entries: list[tuple[str, str, str]] = []

    def _line(self, stamp: str, level: str, message: str) -> Text:
        p = palette(self)
        style = {"ok": p.ok, "warn": p.warn, "error": f"bold {p.error}"}.get(level, p.panel_fg)
        return Text.assemble((stamp + " ", p.dim), (message, style))

    def add(self, level: str, message: str) -> None:
        entry = (time.strftime("%H:%M:%S"), level, message)
        self._entries = self._entries[-(self.MAX - 1):] + [entry]
        self.write(self._line(*entry))

    def recolor(self) -> None:
        """Redraw all messages in the current theme's colors."""
        self.clear()
        for entry in self._entries:
            self.write(self._line(*entry))


class FKey(Static):
    def __init__(self, num: int, label: str, action: str):
        super().__init__(id=f"fkey{num}")
        self.num = num
        self.label_text = label
        self.action = action

    def on_mount(self) -> None:
        self.set_label(self.label_text)

    def set_label(self, label: str) -> None:
        self.label_text = label
        p = palette(self)
        self.update(Text.assemble((f"{self.num:>2}", f"{p.fkey_num_fg} on {p.fkey_num_bg}"),
                                  (f"{label:<7}", f"{p.bar_fg} on {p.bar_bg}")))

    async def on_click(self) -> None:
        await self.app.run_action(self.action)


class FKeyBar(Horizontal):
    KEYS = [(1, "Help", "help"), (2, "Edit", "edit"), (3, "PriDn", "priority(-1)"),
            (4, "PriUp", "priority(1)"), (5, "Copy", "copy"), (6, "Move", "move"),
            (7, "Mkdir", "mkdir"), (8, "Delete", "delete"), (9, "Connect", "connect"), (10, "Quit", "quit"),
            (11, "Thrd-", "threads(-1)"), (12, "Thrd+", "threads(1)")]
    SFTP_KEYS = (11, 12)  # shown only while connected with sftp://

    def compose(self):
        for num, label, action in self.KEYS:
            key = FKey(num, label, action)
            key.display = num not in self.SFTP_KEYS
            yield key

    def show_sftp_keys(self, show: bool) -> None:
        for num in self.SFTP_KEYS:
            self.query_one(f"#fkey{num}", FKey).display = show

    def set_label(self, num: int, label: str) -> None:
        self.query_one(f"#fkey{num}", FKey).set_label(label)

    def recolor(self) -> None:
        for key in self.query(FKey):
            key.set_label(key.label_text)
