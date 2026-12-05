"""A file panel: one directory listing, local or remote, in Midnight Commander style."""

from __future__ import annotations

from dataclasses import dataclass

from rich.text import Text
from textual import events
from textual.binding import Binding
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import DataTable

from ..fs import Entry, FileSystem, join, parent, sort_entries
from ..transfer import human_size

UP_KEY = ".."



def palette(widget):
    """The active color palette (see fdtui.themes)."""
    from ..themes import DEFAULT_THEME, THEMES

    return getattr(widget.app, "palette", THEMES[DEFAULT_THEME])


@dataclass
class Selection:
    """Items an operation applies to: the marked entries, or else the one under the cursor."""

    fs: FileSystem
    dir: str
    entries: list[Entry]


class PanelTable(DataTable):
    BINDINGS = [
        Binding("backspace", "go_up", "Parent", show=False),
        Binding("insert,space", "toggle_mark", "Mark", show=False),
        Binding("asterisk", "invert_marks", "Invert", show=False),
        Binding("plus", "mark_all", "Mark all", show=False),
        Binding("minus", "unmark_all", "Unmark all", show=False),
    ]

    def action_go_up(self) -> None:
        self.post_message(FilePanel.GoUp())

    def action_toggle_mark(self) -> None:
        self.post_message(FilePanel.ToggleMark())

    def action_invert_marks(self) -> None:
        self.post_message(FilePanel.MarkMany("invert"))

    def action_mark_all(self) -> None:
        self.post_message(FilePanel.MarkMany("all"))

    def action_unmark_all(self) -> None:
        self.post_message(FilePanel.MarkMany("none"))


class FilePanel(Vertical):
    """Shows one directory of a FileSystem. ``fs`` is None when disconnected."""

    class GoUp(Message):
        pass

    class ToggleMark(Message):
        pass

    class MarkMany(Message):
        def __init__(self, how: str):
            super().__init__()
            self.how = how

    class Failed(Message):
        def __init__(self, panel: FilePanel, error: str):
            super().__init__()
            self.panel = panel
            self.error = error

    def __init__(self, side: str, **kw):
        super().__init__(**kw)
        self.side = side
        self.fs: FileSystem | None = None
        self.path = ""
        self.entries: list[Entry] = []
        self.marked: set[str] = set()
        self.show_hidden = False
        self.placeholder = "Not connected"
        self._loading = False

    def compose(self):
        yield PanelTable(cursor_type="row", show_row_labels=False, cell_padding=0, zebra_stripes=False)

    @property
    def table(self) -> PanelTable:
        return self.query_one(PanelTable)

    def on_mount(self) -> None:
        self._build_columns()
        self.show_placeholder(self.placeholder)

    def on_resize(self, event: events.Resize) -> None:
        self._render_rows(keep_cursor=True)

    def focus_table(self) -> None:
        self.table.focus()

    # -- loading ------------------------------------------------------------

    def attach(self, fs: FileSystem | None, placeholder: str = "Not connected") -> None:
        self.fs = fs
        self.path = ""
        self.entries = []
        self.marked.clear()
        self.placeholder = placeholder
        if fs is None:
            self.show_placeholder(placeholder)

    def show_placeholder(self, text: str) -> None:
        self.placeholder = text
        self.entries = []
        self.border_title = f" {self.side} "
        self.border_subtitle = ""
        t = self.table
        t.clear()
        t.add_row(Text(text, style=f"italic {palette(self).panel_fg}"), "", "", key="__placeholder__")

    async def load(self, path: str, select: str | None = None) -> bool:
        """List ``path``. Returns False (and posts Failed) if it can't be read."""
        if self.fs is None:
            return False
        self._loading = True
        try:
            entries = await self.fs.list(path)
        except Exception as e:  # noqa: BLE001 - any listing error is shown to the user
            self.post_message(self.Failed(self, str(e)))
            return False
        finally:
            self._loading = False
        if path != self.path:
            self.marked.clear()
        self.path = path
        self.entries = sort_entries(entries)
        self.marked &= {e.name for e in self.entries}
        self._render_rows(select=select, keep_cursor=select is None)
        return True

    async def reload(self) -> None:
        if self.fs is not None and self.path:
            await self.load(self.path)

    # -- rendering ----------------------------------------------------------

    SIZE_W = 9
    TIME_W = 15

    def _name_width(self) -> int:
        # panel width minus border (2), scrollbar (1) and the other columns
        return max(10, self.size.width - 3 - self.SIZE_W - self.TIME_W)

    def _build_columns(self) -> None:
        t = self.table
        t.clear(columns=True)
        t.add_column(Text("Name", justify="center"), key="name", width=self._name_width())
        t.add_column(Text("Size", justify="right"), key="size", width=self.SIZE_W)
        t.add_column(Text("Modify time", justify="right"), key="mtime", width=self.TIME_W)

    def _visible(self) -> list[Entry]:
        if self.show_hidden:
            return self.entries
        return [e for e in self.entries if not e.name.startswith(".")]

    def _row(self, e: Entry) -> tuple[Text, Text, Text]:
        marked = e.name in self.marked
        p = palette(self)
        if marked:
            style = f"bold {p.marked}"
        elif e.is_dir:
            style = f"bold {p.dir}"
        elif e.is_link:
            style = p.link
        elif "x" in e.perms[1:]:
            style = f"bold {p.exec}"
        else:
            style = p.panel_fg
        prefix = "/" if e.is_dir else ("@" if e.is_link else ("*" if "x" in e.perms[1:] else " "))
        if marked:
            prefix = "*"
        width = self._name_width()
        name = prefix + e.name
        if len(name) > width:
            name = name[: width - 1] + "~"
        size = "<DIR>" if e.is_dir else human_size(e.size)
        mtime = e.mtime[2:] if len(e.mtime) == 16 else e.mtime  # "YY-MM-DD HH:MM"
        return (Text(name, style=style, no_wrap=True),
                Text(size, style=style, justify="right", no_wrap=True),
                Text(mtime, style=style, justify="right", no_wrap=True))

    def _render_rows(self, select: str | None = None, keep_cursor: bool = False) -> None:
        if not self.is_mounted:
            return
        t = self.table
        if self.fs is None or not self.path:
            self._build_columns()
            self.show_placeholder(self.placeholder)
            return
        current = self.current_name() if keep_cursor else None
        old_row = t.cursor_row
        self._build_columns()
        if self.path != "/":
            up = f"bold {palette(self).dir}"
            t.add_row(Text("/..", style=up), Text("UP--DIR", style=up, justify="right"), "",
                      key=UP_KEY)
        for e in self._visible():
            t.add_row(*self._row(e), key="n:" + e.name)
        target = select or current
        row = 0
        if target:
            key = UP_KEY if target == UP_KEY else "n:" + target
            try:
                row = t.get_row_index(key)
            except Exception:  # noqa: BLE001 - row not present
                row = min(old_row, t.row_count - 1) if keep_cursor else 0
        t.move_cursor(row=max(0, row), animate=False)
        self._update_titles()

    def _update_titles(self) -> None:
        label = getattr(self.fs, "label", self.side)
        self.border_title = f" {label}: {self.path} " if label != "Local" else f" {self.path} "
        vis = self._visible()
        if self.marked:
            total = sum(e.size for e in self.entries if e.name in self.marked and not e.is_dir)
            self.border_subtitle = f" {human_size(total)} in {len(self.marked)} marked "
        else:
            nfiles = sum(1 for e in vis if not e.is_dir)
            ndirs = len(vis) - nfiles
            hidden = len(self.entries) - len(vis)
            extra = f", {hidden} hidden" if hidden else ""
            self.border_subtitle = f" {ndirs} dirs, {nfiles} files{extra} "

    # -- cursor and marks -----------------------------------------------------

    def current_name(self) -> str | None:
        t = self.table
        if t.row_count == 0:
            return None
        try:
            key = t.coordinate_to_cell_key((t.cursor_row, 0)).row_key.value
        except Exception:  # noqa: BLE001 - empty table
            return None
        if key == UP_KEY:
            return UP_KEY
        if key and key.startswith("n:"):
            return key[2:]
        return None

    def current_entry(self) -> Entry | None:
        name = self.current_name()
        return next((e for e in self.entries if e.name == name), None)

    def selection(self) -> Selection | None:
        if self.fs is None or not self.path:
            return None
        if self.marked:
            items = [e for e in self.entries if e.name in self.marked]
        else:
            e = self.current_entry()
            items = [e] if e else []
        return Selection(self.fs, self.path, items) if items else None

    def on_file_panel_toggle_mark(self, msg: ToggleMark) -> None:
        msg.stop()
        e = self.current_entry()
        if e:
            self.marked ^= {e.name}
            row = self.table.cursor_row
            self._render_rows(keep_cursor=True)
            self.table.move_cursor(row=min(row + 1, self.table.row_count - 1), animate=False)

    def on_file_panel_mark_many(self, msg: MarkMany) -> None:
        msg.stop()
        names = {e.name for e in self._visible() if not e.is_dir or msg.how == "invert"}
        if msg.how == "all":
            self.marked |= names
        elif msg.how == "none":
            self.marked.clear()
        else:
            self.marked ^= {e.name for e in self._visible()}
        self._render_rows(keep_cursor=True)

    async def on_file_panel_go_up(self, msg: GoUp) -> None:
        msg.stop()
        await self.go_up()

    async def go_up(self) -> None:
        if self.fs is None or not self.path or self.path == "/":
            return
        old = self.path.rstrip("/").rsplit("/", 1)[-1]
        await self.load(parent(self.path), select=old)

    async def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        if self._loading:
            return
        key = event.row_key.value
        if key == UP_KEY:
            await self.go_up()
            return
        e = self.current_entry()
        if e is None:
            return
        if e.is_dir:
            await self.load(join(self.path, e.name))
