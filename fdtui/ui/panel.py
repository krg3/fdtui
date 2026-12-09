"""A file panel: one directory listing, local or remote, in Midnight Commander style."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from rich.text import Text
from textual import events
from textual.binding import Binding
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import DataTable, Input

from ..fs import Entry, FileSystem, join, parent, sort_entries
from ..transfer import human_size
from .search import SearchBar, matches

Sizer = Callable[[str], Awaitable[int]]  # total bytes under a directory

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
        Binding("home", "cursor_first", "First", show=False),
        Binding("end", "cursor_last", "Last", show=False),
        Binding("ctrl+f,slash", "search", "Search", show=False),
        Binding("escape", "clear_search", "Clear search", show=False),
    ]

    def action_cursor_first(self) -> None:
        if self.row_count:
            self.move_cursor(row=0, animate=False)

    def action_cursor_last(self) -> None:
        if self.row_count:
            self.move_cursor(row=self.row_count - 1, animate=False)

    def action_search(self) -> None:
        self.post_message(FilePanel.Search(clear=False))

    def action_clear_search(self) -> None:
        self.post_message(FilePanel.Search(clear=True))

    async def _on_click(self, event: events.Click) -> None:
        """Mouse: a click moves the cursor (and focus) to the row; a double click opens a
        directory or transfers a file. Replaces DataTable's "click the highlighted row = Enter"."""
        event.prevent_default()  # skip DataTable._on_click
        event.stop()
        meta = event.style.meta
        row = meta.get("row")
        if row is None or row < 0:  # header or empty space below the rows
            return
        self.focus()
        self.move_cursor(row=row, animate=False)
        if event.chain >= 2:
            self.post_message(FilePanel.Activate())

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

    class Search(Message):
        def __init__(self, clear: bool):
            super().__init__()
            self.clear = clear

    class Activate(Message):
        """Double click on the highlighted row."""

    class TransferRequested(Message):
        """Double click on a file: the app copies it to the other panel."""

        def __init__(self, panel: FilePanel, entry: Entry):
            super().__init__()
            self.panel = panel
            self.entry = entry

    class ConnectRequested(Message):
        """Double click on a disconnected panel."""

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
        self.filter = ""  # search ("/"): only names matching this are shown
        self.sizer: Sizer | None = None  # set by the app; sizes marked directories
        self.dir_sizes: dict[str, int | None] = {}  # name -> bytes (None: couldn't tell)

    def compose(self):
        yield PanelTable(cursor_type="row", show_row_labels=False, cell_padding=0, zebra_stripes=False)
        yield SearchBar()

    @property
    def search_bar(self) -> SearchBar:
        return self.query_one(SearchBar)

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

    def attach(self, fs: FileSystem | None, placeholder: str = "Not connected", sizer: Sizer | None = None) -> None:
        self.fs = fs
        self.sizer = sizer
        self.path = ""
        self.entries = []
        self.marked.clear()
        self.dir_sizes = {}
        self._set_filter("")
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
            self._set_filter("")
        self.path = path
        self.entries = sort_entries(entries)
        self.marked &= {e.name for e in self.entries}
        self.dir_sizes = {}  # contents may have changed
        self._render_rows(select=select, keep_cursor=select is None)
        self._size_marked_dirs()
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

    def _visible(self, filtered: bool = True) -> list[Entry]:
        out = self.entries if self.show_hidden else [e for e in self.entries if not e.name.startswith(".")]
        if filtered and self.filter:
            out = [e for e in out if matches(e.name, self.filter)]
        return out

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
        if e.is_dir:
            known = self.dir_sizes.get(e.name)
            size = human_size(known) if known is not None else "<DIR>"
        else:
            size = human_size(e.size)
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
        if self.path != "/" and not self.filter:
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
        parts = []
        if self.marked:
            parts.append(self.marked_summary())
        else:
            vis = self._visible(filtered=False)
            nfiles = sum(1 for e in vis if not e.is_dir)
            hidden = len(self.entries) - len(vis)
            parts.append(f"{len(vis) - nfiles} dirs, {nfiles} files" + (f", {hidden} hidden" if hidden else ""))
        if self.filter:
            parts.append(f"/{self.filter}: {len(self._visible())} of {len(self._visible(filtered=False))}")
        self.border_subtitle = " " + " │ ".join(parts) + " "

    def marked_summary(self) -> str:
        """E.g. "2 dirs, 5 files marked: 1.4 GiB"; "+ (counting…)" while directory sizes are worked out."""
        marked = [e for e in self.entries if e.name in self.marked]
        dirs = [e for e in marked if e.is_dir]
        files = [e for e in marked if not e.is_dir]
        total = sum(e.size for e in files) + sum(self.dir_sizes.get(d.name) or 0 for d in dirs)
        counting = self.sizer is not None and any(d.name not in self.dir_sizes for d in dirs)
        unknown = any(d.name in self.dir_sizes and self.dir_sizes[d.name] is None for d in dirs) or (
            dirs and self.sizer is None)
        what = []
        if dirs:
            what.append(f"{len(dirs)} dir{'s' if len(dirs) != 1 else ''}")
        if files:
            what.append(f"{len(files)} file{'s' if len(files) != 1 else ''}")
        size = human_size(total) + ("+" if counting or unknown else "")
        return f"{', '.join(what)} marked: {size}" + (" (counting…)" if counting else "")

    # -- sizes of marked directories --------------------------------------------

    def _size_marked_dirs(self) -> None:
        if self.sizer is None or self.fs is None:
            return
        todo = [e.name for e in self.entries if e.is_dir and e.name in self.marked and e.name not in self.dir_sizes]
        if todo:
            self.run_worker(self._compute_sizes(self.path, todo), group=f"sizes-{self.id}", exclusive=True)

    async def _compute_sizes(self, path: str, names: list[str]) -> None:
        assert self.sizer is not None
        for name in names:
            if self.path != path or name not in self.marked or name in self.dir_sizes:
                continue
            try:
                size: int | None = await self.sizer(join(path, name))
            except Exception:  # noqa: BLE001 - unreadable: shown as "+"
                size = None
            if self.path != path:
                return
            self.dir_sizes[name] = size
            e = next((x for x in self.entries if x.name == name), None)
            if e is not None:
                try:
                    self.table.update_cell("n:" + name, "size", self._row(e)[1])
                except Exception:  # noqa: BLE001 - row filtered out or gone
                    pass
            self._update_titles()

    # -- search -----------------------------------------------------------------

    def _set_filter(self, text: str) -> None:
        self.filter = text
        if not text and self.is_mounted:
            self.search_bar.hide()

    def on_file_panel_search(self, msg: Search) -> None:
        msg.stop()
        if msg.clear:
            if self.filter:
                self._set_filter("")
                self._render_rows(keep_cursor=True)
        elif self.fs is not None and self.path:
            self.search_bar.open(self.filter)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input is not self.search_bar:
            return
        event.stop()
        self.filter = event.value
        self._render_rows()  # cursor to the first match

    def on_search_bar_navigate(self, msg: SearchBar.Navigate) -> None:
        """Arrow keys, Page Up/Down and Insert typed in the search bar act on the list."""
        msg.stop()
        if msg.action == "toggle_mark":
            self.post_message(self.ToggleMark())
        else:
            getattr(self.table, f"action_{msg.action}")()

    def on_search_bar_closed(self, msg: SearchBar.Closed) -> None:
        msg.stop()
        if msg.clear:
            self._set_filter("")
            self._render_rows(keep_cursor=True)
        self.search_bar.hide()  # a kept filter shows in the panel's bottom border
        self.focus_table()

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
            self._size_marked_dirs()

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
        self._size_marked_dirs()

    async def on_file_panel_activate(self, msg: Activate) -> None:
        msg.stop()
        if self._loading:
            return
        if self.fs is None or not self.path:
            self.post_message(self.ConnectRequested())
            return
        if self.current_name() == UP_KEY:
            await self.go_up()
            return
        e = self.current_entry()
        if e is None:
            return
        if e.is_dir:
            await self.load(join(self.path, e.name))
        else:
            self.post_message(self.TransferRequested(self, e))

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
