"""fdtui main application."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import posixpath
import shutil
import subprocess
import tempfile

from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import ContentSwitcher, Static

from . import __version__
from .activity import Activity, ActivityLog
from .config import (CONFIG_FILE, HISTORY_LOG, Bookmark, Config, load_config, remember_server, set_conf_value,
                     write_example_config)
from .connection import Connection
from .fs import join
from .fs.local import LocalFS
from .info import TreeInfo, fs_tree_info, local_tree_info, remote_tree_info_ssh
from .jar import ensure_local_jar
from .java_setup import (MIN_JAVA, JavaProbe, interactive_install_argv, plan_install, probe_local,
                         probe_remote)
from .remote_setup import find_remote_jar, upload_jar
from .themes import DEFAULT_THEME, THEMES, css_variables, textual_theme
from .transfer import COPY, DOWN, MOVE, THREADS_MAX, THREADS_MIN, UP, Job, State, TransferQueue, human_size
from .ui.bottom import ActivityPane, FKeyBar, MessageLog, SearchRequested, TransferPane, TransferTable
from .ui.dialogs import (BookmarksDialog, ConfirmDialog, ConnectDialog, CopyDialog, Dialog, HelpScreen,
                         InfoDialog, InputDialog, JarUploadDialog, SettingsDialog)
from .ui.panel import UP_KEY, FilePanel
from .ui.search import SearchBar
from .urls import ConnInfo, URLError, parse_url
from .verify import can_verify

class FdtuiApp(App):
    TITLE = "fdtui"
    ENABLE_COMMAND_PALETTE = False
    # Colors come from the active theme (fdtui/themes.py) as $fd-* variables.
    CSS = """
    Screen { background: $fd-panel-bg; layers: base overlay; }

    #titlebar { height: 1; background: $fd-bar-bg; color: $fd-bar-fg; padding: 0 1; }

    #panels { height: 1fr; }
    FilePanel {
        width: 1fr; height: 1fr;
        background: $fd-panel-bg;
        border: double $fd-border;
        border-title-align: center; border-subtitle-align: center;
        border-title-color: $fd-title-fg; border-subtitle-color: $fd-title-fg;
    }
    FilePanel:focus-within { border-title-background: $fd-bar-bg; border-title-color: $fd-bar-fg; }

    DataTable {
        background: $fd-panel-bg; color: $fd-panel-fg; height: 1fr;
        scrollbar-background: $fd-panel-bg; scrollbar-color: $fd-scrollbar; scrollbar-color-hover: $fd-cursor-bg;
        scrollbar-background-hover: $fd-panel-bg; scrollbar-background-active: $fd-panel-bg;
        scrollbar-size-vertical: 1;
    }
    DataTable:focus { background-tint: #000000 0%; }
    DataTable > .datatable--header { background: $fd-panel-bg; color: $fd-header; text-style: bold; }
    DataTable:focus > .datatable--header { background: $fd-panel-bg; background-tint: #000000 0%; }
    DataTable > .datatable--cursor { background: $fd-panel-bg; color: $fd-panel-fg; text-style: none; }
    DataTable:focus > .datatable--cursor { background: $fd-cursor-bg; color: $fd-cursor-fg; text-style: none; }
    /* While typing in a pane's search bar, its list keeps showing the cursor. */
    FilePanel:focus-within DataTable > .datatable--cursor,
    #transfers-box:focus-within DataTable > .datatable--cursor {
        background: $fd-cursor-bg; color: $fd-cursor-fg; text-style: none;
    }
    DataTable > .datatable--hover { background: $fd-panel-bg; }

    #bottom { height: 12; }
    #transfers-box, #messages-box {
        background: $fd-panel-bg; border: double $fd-border; border-title-align: left;
        border-title-color: $fd-title-fg;
    }
    #transfers-box { width: 2fr; }
    #bottom.activity-view #transfers-box { width: 3fr; }
    #transfers-box:focus-within { border-title-background: $fd-bar-bg; border-title-color: $fd-bar-fg; }
    #messages-box { width: 1fr; }
    TransferPane, ActivityPane { overflow-x: hidden; }
    SearchBar { background: $fd-input-bg; color: $fd-input-fg; }
    SearchBar > .input--placeholder { color: $fd-dialog-dim; }
    MessageLog { background: $fd-panel-bg; scrollbar-background: $fd-panel-bg; scrollbar-color: $fd-scrollbar;
                 scrollbar-size-vertical: 1; }

    FKeyBar { height: 1; background: $fd-fkey-num-bg; }
    FKey { width: 1fr; height: 1; background: $fd-fkey-num-bg; }
    FKey:hover { text-style: reverse; }

    /* dialogs */
    .dialog-screen { align: center middle; background: #000000 40%; }
    .dialog {
        width: 64; height: auto; max-height: 90%;
        background: $fd-dialog-bg; color: $fd-dialog-fg;
        border: double $fd-dialog-fg; border-title-align: center; border-title-color: $fd-dialog-fg;
        border-title-style: bold; padding: 0 1;
    }
    .dialog.danger { background: $fd-danger-bg; color: $fd-danger-fg; border: double $fd-danger-fg;
                     border-title-color: $fd-danger-fg; }
    .dialog.connect { width: 76; }
    .dialog.help { width: 92; height: 36; }
    .dialog.settings { width: 60; }
    .dialog.info { width: auto; min-width: 50; max-width: 90%; }
    .dialog.settings #theme-list { height: auto; max-height: 8; }
    .dialog.connect #servers { max-height: 8; margin-top: 0; }
    #bottom-switcher { height: 1fr; }
    ProgressBar { margin: 1 0 0 0; }
    ProgressBar Bar { width: 1fr; }
    ProgressBar Bar > .bar--bar { color: $fd-progress; background: $fd-progress-empty; }
    ProgressBar Bar > .bar--complete { color: $fd-ok; }
    .dialog.bookmarks { width: 90; }
    .dialog.help VerticalScroll { height: 1fr; scrollbar-background: $fd-dialog-bg; scrollbar-color: $fd-dialog-fg; }
    .dialog Label { margin-top: 1; }
    .dialog-message { margin: 1 0; }
    .dialog-help { margin-top: 1; color: $fd-dialog-dim; }
    .dialog-error { color: $fd-danger-bg; text-style: bold; height: auto; }
    .dialog Input {
        background: $fd-input-bg; color: $fd-input-fg; border: none; height: 1; padding: 0 1;
    }
    .dialog Input:focus { background: $fd-input-bg; border: none; }
    .dialog Input > .input--cursor { background: $fd-input-fg; color: $fd-input-bg; }
    .dialog Input > .input--suggestion { color: $fd-dialog-dim; }
    .dialog Input > .input--placeholder { color: $fd-dialog-dim; }
    .dialog OptionList {
        background: $fd-dialog-bg; color: $fd-dialog-fg; border: none; height: auto; max-height: 20;
        margin-top: 1; padding: 0;
    }
    .dialog OptionList:focus { background-tint: #000000 0%; border: none; }
    .dialog OptionList > .option-list--option-highlighted {
        background: $fd-button-focus-bg; color: $fd-button-focus-fg; text-style: none;
    }
    .dialog OptionList:focus > .option-list--option-highlighted {
        background: $fd-button-focus-bg; color: $fd-button-focus-fg;
    }
    .dialog OptionList > .option-list--option-hover { background: $fd-dialog-bg; }
    .dialog Checkbox { background: $fd-dialog-bg; color: $fd-dialog-fg; border: none; padding: 0; height: 1; }
    .dialog Checkbox:focus { background-tint: #000000 0%; border: none; }
    .dialog Checkbox:focus > .toggle--label { background: $fd-button-focus-bg; color: $fd-button-focus-fg; }
    .dialog Checkbox > .toggle--button { background: $fd-input-bg; color: $fd-input-bg; }
    .dialog Checkbox.-on > .toggle--button { color: $fd-input-fg; }
    .dialog-buttons { height: 1; margin: 1 0 0 0; align: center middle; }
    .dialog Button {
        min-width: 0; width: auto; height: 1; border: none; margin: 0 1; padding: 0;
        background: $fd-dialog-bg; color: $fd-dialog-fg; text-style: none;
    }
    .dialog.danger Button { background: $fd-danger-bg; color: $fd-danger-fg; }
    .dialog Button.default { text-style: bold; }
    .dialog Button:focus { background: $fd-button-focus-bg; color: $fd-button-focus-fg; text-style: bold; }
    .dialog Button:hover { background: $fd-button-focus-bg; color: $fd-button-focus-fg; }
    """

    BINDINGS = [
        Binding("f1", "help", "Help"),
        Binding("question_mark", "help", "Help", show=False),
        Binding("f2", "edit", "Edit"),
        Binding("f3", "priority(-1)", "Lower priority"),
        Binding("f4", "priority(1)", "Raise priority"),
        Binding("f5", "copy", "Copy"),
        Binding("f6", "move", "Move"),
        Binding("f7", "mkdir", "Mkdir"),
        Binding("f8", "delete", "Delete"),
        Binding("f9", "connect", "Connect"),
        Binding("f10,ctrl+q", "quit", "Quit", priority=True),
        Binding("f11", "threads(-1)", "Fewer sftp threads"),
        Binding("f12", "threads(1)", "More sftp threads"),
        Binding("f18", "rename", "Rename", show=False),  # Shift+F6
        Binding("i,I", "info", "Information", show=False),
        Binding("a,A", "show_activity", "Activity", show=False),
        Binding("t,T", "show_transfers", "Transfers", show=False),
        Binding("s,S", "settings", "Settings", show=False),
        Binding("p,P", "toggle_queue", "Start/stop queue", show=False),
        Binding("ctrl+r", "rescan", "Rescan", show=False),
        Binding("ctrl+h", "toggle_hidden", "Hidden", show=False),
        Binding("ctrl+d", "disconnect", "Disconnect", show=False),
        Binding("tab", "switch_panel(1)", "Next pane", show=False, priority=True),
        Binding("shift+tab", "switch_panel(-1)", "Previous pane", show=False, priority=True),
        Binding("ctrl+backslash,ctrl+b", "bookmarks", "Bookmarks", show=False),
    ]

    def __init__(self, cfg: Config, start_url: ConnInfo | None = None, start_dir: str | None = None):
        super().__init__()
        self.cfg = cfg
        self.start_url = start_url
        self.start_dir = start_dir or os.getcwd()
        self.conn: Connection | None = None
        self.queue = TransferQueue(self._queue_changed, self.log_msg, self._job_finished)
        self.queue.sftp_threads = cfg.sftp_threads
        self.activity = ActivityLog(HISTORY_LOG, cfg.history)
        self._sync_pending = False
        self._last_panel = "left"
        self._done_seen: set[int] = set()
        self.jar_task: asyncio.Task | None = None
        self.theme_name = cfg.theme if cfg.theme in cfg.themes else DEFAULT_THEME
        self.palette = cfg.themes[self.theme_name]
        for name, pal in cfg.themes.items():
            self.register_theme(textual_theme(name, pal))
        self.theme = f"fdtui-{self.theme_name}"

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        # While a dialog is open, keys belong to it (letters, F-keys); only quitting stays global.
        own = {b.action.split("(")[0] for b in self.BINDINGS} - {"quit", "switch_panel"}  # type: ignore[union-attr]
        if action in own and isinstance(self.focused, SearchBar):
            # Letter keys type into the search. In a file panel's search the F-keys and
            # Ctrl keys still work (F5 copies what you marked while searching); in the
            # bottom pane's they would act on a file panel instead, so they don't.
            if self.focused.id == "bottom-search" or action in self._letter_actions:
                return False
        if isinstance(self.screen, Dialog) and action in own:
            return False
        if action == "threads" and not self.sftp_connected:
            return False  # F11/F12 only mean something with sftp://
        return True

    @property
    def _letter_actions(self) -> set[str]:
        """Actions bound to a key that types a character (I, A, T, S, P, ?), which typing in
        a search must not trigger."""
        typed = {"question_mark"}
        return {b.action.split("(")[0] for b in self.BINDINGS  # type: ignore[union-attr]
                if any(len(k.strip()) == 1 or k.strip() in typed for k in b.key.split(","))}  # type: ignore[union-attr]

    def get_theme_variable_defaults(self) -> dict[str, str]:
        return css_variables(THEMES[DEFAULT_THEME])

    def apply_theme(self, name: str) -> None:
        """Switch to theme ``name`` and redraw everything drawn with Rich styles."""
        if name not in self.cfg.themes:
            return
        self.theme_name = name
        self.palette = self.cfg.themes[name]
        self.theme = f"fdtui-{name}"
        try:
            for p in (self.left, self.right):
                p._render_rows(keep_cursor=True)
            self.transfers._shown = []
            self.transfers.sync()
            self.activity_pane.sync(force=True)
            self.messages.recolor()
            self.query_one(FKeyBar).recolor()
        except Exception:  # noqa: BLE001 - before mount
            pass

    # -- layout ---------------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Static(id="titlebar")
        with Horizontal(id="panels"):
            yield FilePanel("Local", id="left")
            yield FilePanel("Remote", id="right")
        with Horizontal(id="bottom"):
            with Vertical(id="transfers-box"):
                with ContentSwitcher(initial="transfers", id="bottom-switcher"):
                    yield TransferPane(self.queue, id="transfers")
                    yield ActivityPane(self.activity, id="activity")
                yield SearchBar(id="bottom-search")
            with Vertical(id="messages-box"):
                yield MessageLog(id="messages")
        yield FKeyBar()

    @property
    def left(self) -> FilePanel:
        return self.query_one("#left", FilePanel)

    @property
    def right(self) -> FilePanel:
        return self.query_one("#right", FilePanel)

    @property
    def messages(self) -> MessageLog:
        return self.query_one("#messages", MessageLog)

    @property
    def transfers(self) -> TransferPane:
        return self.query_one("#transfers", TransferPane)

    @property
    def activity_pane(self) -> ActivityPane:
        return self.query_one("#activity", ActivityPane)

    @property
    def bottom_table(self) -> TransferPane | ActivityPane:
        """The table shown in the bottom pane: the transfer queue or the activity log."""
        return self.activity_pane if self._bottom_view() == "activity" else self.transfers

    def _bottom_view(self) -> str:
        return self.query_one("#bottom-switcher", ContentSwitcher).current or "transfers"

    def _update_bottom_title(self) -> None:
        box = self.query_one("#transfers-box")
        if self._bottom_view() == "activity":
            box.border_title = self.activity_pane.title()
            box.border_subtitle = " T transfers "
        else:
            box.border_title = self.transfers.title()
            box.border_subtitle = " P start/stop · F3/F4 priority · A activity "

    async def on_mount(self) -> None:
        self.query_one("#messages-box").border_title = " Messages "
        self.transfers.sync()
        self._update_bottom_title()
        for p in (self.left, self.right):
            p.show_hidden = self.cfg.show_hidden
        self.left.attach(LocalFS(), sizer=self._local_dir_size)
        self.right.attach(None, "Not connected — press F9 to connect")
        await self.left.load(self.start_dir)
        self.left.focus_table()
        self._update_titlebar()
        self.log_msg("info", f"fdtui {__version__}. F9 connects, F1 shows help.")
        created = write_example_config()
        if created:
            self.log_msg("info", f"Wrote example config to {created}")
        if problem := self.cfg.check_lftp():
            self.log_msg("warn", problem)
        if not self.cfg.fdt.jar_path.is_file():
            self.jar_task = asyncio.create_task(ensure_local_jar(self.cfg, self.log_msg))
        elif problem := self.cfg.check_fdt():
            self.log_msg("warn", problem)
        if self.start_url:
            self.do_connect(self.start_url)

    @property
    def sftp_connected(self) -> bool:
        return self.conn is not None and self.conn.info.scheme == "sftp"

    def _update_titlebar(self) -> None:
        remote = self.conn.label if self.conn else "not connected"
        mode = ""
        if self.conn and self.conn.info.is_fdt:
            mode = "  [FDT transfers]"
        elif self.sftp_connected:
            n = self.queue.sftp_threads
            mode = f"  [sftp threads: {n}]"
        self.query_one("#titlebar", Static).update(f"fdtui {__version__}   Local ⇄ {remote}{mode}")
        self.query_one(FKeyBar).show_sftp_keys(self.sftp_connected)

    def action_threads(self, delta: int) -> None:
        """F11/F12 (sftp:// only): connections per file for downloads, lftp pget -n."""
        n = max(THREADS_MIN, min(THREADS_MAX, self.queue.sftp_threads + delta))
        if n == self.queue.sftp_threads:
            self.log_msg("info", f"sftp threads already at the {'minimum' if delta < 0 else 'maximum'} ({n})")
            return
        self.queue.sftp_threads = n
        cur = self.queue.current
        running = cur is not None and cur.method == "sftp" and cur.direction == DOWN
        later = " (from the next job)" if running else ""
        self.log_msg("info", f"sftp download threads: {n}{later}")
        self._update_titlebar()

    # -- messages and queue updates -----------------------------------------

    def log_msg(self, level: str, message: str) -> None:
        try:
            self.messages.add(level, message)
        except Exception:  # noqa: BLE001 - before mount, or during shutdown
            pass

    def _queue_changed(self) -> None:
        # Progress callbacks can be frequent; batch UI updates.
        if not self._sync_pending:
            self._sync_pending = True
            self.set_timer(0.2, self._sync_transfers)

    async def _sync_transfers(self) -> None:
        self._sync_pending = False
        try:
            self.transfers.sync()
            self.activity_pane.sync()
            self._update_bottom_title()
        except Exception:  # noqa: BLE001 - during shutdown
            return
        # Refresh panels showing a directory a job just finished writing into.
        for job in self.queue.jobs:
            if job.state == State.DONE and job.id not in self._done_seen:
                self._done_seen.add(job.id)
                for panel in (self.left, self.right):
                    if panel.path in (job.dest_dir, posixpath.dirname(job.src)):
                        await panel.reload()

    # -- panel helpers --------------------------------------------------------

    def active_panel(self) -> FilePanel:
        focused = self.focused
        for p in (self.left, self.right):
            if focused is not None and p in focused.ancestors_with_self:
                return p
        return self.left if self._last_panel == "left" else self.right

    def other_panel(self, panel: FilePanel) -> FilePanel:
        return self.right if panel is self.left else self.left

    def on_descendant_focus(self, event) -> None:
        for p in (self.left, self.right):
            if p in event.widget.ancestors_with_self:
                self._last_panel = p.id or "left"

    def on_file_panel_failed(self, msg: FilePanel.Failed) -> None:
        self.log_msg("error", msg.error)
        if msg.panel is self.right and self.conn and not self.conn.fs.alive:
            self.log_msg("error", "Connection lost")
            self.run_worker(self._drop_connection(), group="conn")

    # -- actions ----------------------------------------------------------------

    def action_help(self) -> None:
        self.push_screen(HelpScreen())

    def action_switch_panel(self, step: int = 1) -> None:
        """Tab / Shift+Tab: local panel → remote panel → bottom pane (queue or activity)."""
        if isinstance(self.screen, Dialog):
            (self.screen.focus_next if step > 0 else self.screen.focus_previous)()
            return
        panes = [self.left, self.right, self.query_one("#transfers-box")]
        focused = self.focused
        here = next((i for i, w in enumerate(panes) if focused is not None and w in focused.ancestors_with_self),
                    0 if self._last_panel == "left" else 1)
        nxt = panes[(here + step) % len(panes)]
        if isinstance(nxt, FilePanel):
            nxt.focus_table()
        else:
            self.bottom_table.focus()

    def _show_bottom(self, view: str) -> None:
        if isinstance(self.screen, Dialog):
            return
        self.query_one("#bottom-search", SearchBar).hide()
        self.query_one("#bottom-switcher", ContentSwitcher).current = view
        self.query_one("#bottom").set_class(view == "activity", "activity-view")
        self.call_after_refresh(self.messages.recolor)  # re-wrap messages to the new width
        self._update_bottom_title()
        (self.activity_pane if view == "activity" else self.transfers).focus()

    def action_show_activity(self) -> None:
        self.activity_pane.sync()
        self._show_bottom("activity")

    def action_show_transfers(self) -> None:
        self._show_bottom("transfers")

    def _highlighted_job(self) -> Job | None:
        jid = self.transfers._current_id()
        return next((j for j in self.queue.jobs if j.id == jid), None)

    def set_job_priority(self, job: Job, priority: int) -> None:
        note = self.queue.set_priority(job, priority)
        if note:
            self.log_msg("info", note)
        self.transfers.sync()

    def action_priority(self, delta: int) -> None:
        """F3/F4: lower/raise the priority (1-5) of the job highlighted in the transfer queue."""
        if self._bottom_view() != "transfers":
            self._show_bottom("transfers")
        job = self._highlighted_job()
        if job is None:
            self.log_msg("info", "The transfer queue is empty")
            return
        self.set_job_priority(job, job.priority + delta)

    # -- search in the bottom pane ("/" in the file panels is handled by FilePanel) --------

    def on_search_requested(self, msg: SearchRequested) -> None:
        bar = self.query_one("#bottom-search", SearchBar)
        if msg.clear:
            self._filter_bottom("")
            bar.hide()
        else:
            bar.open(self.bottom_table.filter)

    def _filter_bottom(self, text: str) -> None:
        table = self.bottom_table
        table.filter = text
        if isinstance(table, TransferPane):
            table._shown = []
            table.sync()
        else:
            table.sync(force=True)
        self._update_bottom_title()

    def on_input_changed(self, event) -> None:
        if getattr(event.input, "id", None) == "bottom-search":
            event.stop()
            self._filter_bottom(event.value)

    def on_search_bar_navigate(self, msg: SearchBar.Navigate) -> None:
        if msg.bar.id != "bottom-search":
            return
        msg.stop()
        if msg.action != "toggle_mark":  # nothing to mark in the bottom pane
            getattr(self.bottom_table, f"action_{msg.action}")()

    def on_search_bar_closed(self, msg: SearchBar.Closed) -> None:
        if msg.bar.id != "bottom-search":
            return
        msg.stop()
        if msg.clear:
            self._filter_bottom("")
        msg.bar.hide()
        self.bottom_table.focus()

    def action_toggle_hidden(self) -> None:
        for p in (self.left, self.right):
            p.show_hidden = not p.show_hidden
            p._render_rows(keep_cursor=True)

    async def action_rescan(self) -> None:
        await self.active_panel().reload()

    async def action_toggle_queue(self) -> None:
        if self.queue.running:
            await self.queue.stop()
            self.log_msg("warn", "Transfer queue stopped")
        elif self.queue.start():
            self.log_msg("info", "Transfer queue started")
        else:
            self.log_msg("info", "Nothing queued: mark files and press F5 (copy) or F6 (move) to queue them")
        self._queue_changed()

    def action_connect(self, initial: str | None = None, error: str = "") -> None:
        def done(info: ConnInfo | None) -> None:
            if info:
                self.do_connect(info)

        self.push_screen(ConnectDialog(self.cfg.servers, initial, error), done)

    @work(exclusive=True, group="conn")
    async def do_connect(self, info: ConnInfo) -> None:
        if info.is_fdt:
            if self.jar_task and not self.jar_task.done():
                self.log_msg("info", "Waiting for the fdt.jar download to finish")
                await self.jar_task
            if not self.cfg.fdt.jar_path.is_file():  # Java is checked (and offered) once connected
                self.log_msg("error", f"Can't use fdt://: FDT jar not found at {self.cfg.fdt.jar_path}")
                return
        if self.conn:
            await self._drop_connection()
        self.right.attach(None, f"Connecting to {info.display()} ...")
        self.log_msg("info", f"Connecting to {info.display()}")
        conn = Connection(info, self.cfg, self.log_msg)
        try:
            start = await conn.open()
        except Exception as e:  # noqa: BLE001 - shown to the user
            await conn.close()
            self.log_msg("error", f"Connection failed: {e}")
            self.right.attach(None, "Connection failed — press F9 to try again")
            # Offer the dialog again with the URL filled in, e.g. to add a password.
            self.action_connect(info.display(), f"Connection failed: {e}")
            return
        self.conn = conn
        remember_server(self.cfg, info.display())
        self.right.attach(conn.fs, sizer=lambda path: self._remote_dir_size(conn, path))
        await self.right.load(start)
        self.log_msg("ok", f"Connected to {info.display()}")
        self._update_titlebar()
        self.right.focus_table()
        if info.is_fdt:
            await self._prepare_fdt_server(conn)

    async def _prepare_fdt_server(self, conn: Connection) -> None:
        """Make sure the server has fdt.jar (copying ours if needed) and Java."""
        try:
            target, present = await find_remote_jar(conn)
        except Exception as e:  # noqa: BLE001
            self.log_msg("warn", f"Could not check for fdt.jar on the server: {e}")
            return
        if present:
            self.log_msg("info", f"Server has fdt.jar at {target}; copies (F5/F6) will use FDT")
        else:
            task = asyncio.create_task(upload_jar(conn, target, lambda sent, total: dialog.set_progress(sent, total)))
            dialog = JarUploadDialog(target, task.cancel)
            await self.push_screen(dialog)
            try:
                await task
            except asyncio.CancelledError:
                self.log_msg("warn", "fdt.jar was not copied to the server; FDT transfers will fail until it is there")
                return
            except Exception as e:  # noqa: BLE001
                self.log_msg("error", f"Copying fdt.jar to the server failed: {e}")
                return
            finally:
                if self.screen is dialog:
                    dialog.dismiss(None)
            self.log_msg("ok", f"Copied fdt.jar to the server ({target})")
        await self._check_java(conn)

    # -- Java (FDT needs it on both sides) ---------------------------------------------

    async def _check_java(self, conn: Connection) -> None:
        """Check Java here and on the server; offer to install it where it is missing or too old."""
        local = await probe_local(self.cfg.fdt.java)
        if not local.ok:
            local = await self._offer_java_install(local, None) or local
        remote = await probe_remote(conn.info, conn.cfg)
        if remote is None:
            self.log_msg("warn", "Could not check for Java on the server over ssh; FDT needs it there")
        elif not remote.ok:
            remote = await self._offer_java_install(remote, conn) or remote
        if local.ok and remote and remote.ok:
            self.log_msg("info", f"Java {local.major} here, Java {remote.major} on the server")

    async def _offer_java_install(self, probe: JavaProbe, conn: Connection | None) -> JavaProbe | None:
        """Show what is missing and how to install it; run the installer if asked.
        Returns a fresh probe after installing, or None if nothing was installed."""
        where = "This computer" if conn is None else f"The server ({conn.info.host})"
        setting, java = ("java", self.cfg.fdt.java) if conn is None else ("remote_java", self.cfg.fdt.remote_java)
        plan = plan_install(probe)
        msg = Text()
        msg.append(f"FDT needs Java {MIN_JAVA} or newer. {where} has {probe.problem}.\n\n")
        msg.append("System:   ", style="bold").append(probe.platform + "\n")
        msg.append("Package:  ", style="bold").append(plan.package + "\n")
        if plan.command:
            msg.append("Command:  ", style="bold").append(plan.command + "\n")
        if plan.note:
            msg.append("\n" + plan.note + "\n")
        if java != "java":
            msg.append(f"\nfdtui.conf sets {setting} = \"{java}\"; make sure it points to the Java you install.\n")
        if plan.command:
            msg.append("\nInstall runs the command in this terminal, so you can type a password if asked.")
            buttons = [("install", "Install"), ("cancel", "Not now")]
        else:
            buttons = [("cancel", "OK")]
        self.log_msg("warn", f"{where} has {probe.problem}; FDT needs Java {MIN_JAVA}+ ({plan.package})")
        choice = await self.push_screen_wait(ConfirmDialog(f"Java missing: {where.lower()}", msg, buttons))
        if choice != "install":
            return None
        try:
            argv, env = interactive_install_argv(plan.command, conn.info if conn else None, self.cfg)
            with self.suspend():
                print(f"fdtui: installing {plan.package} on {where.lower()}\n  {plan.command}\n", flush=True)
                rc = subprocess.run(argv, env={**os.environ, **env}).returncode
                try:
                    input(f"\n{'Finished' if rc == 0 else f'Failed (exit status {rc})'}. "
                          "Press Enter to return to fdtui...")
                except EOFError:
                    pass
        except Exception as e:  # noqa: BLE001 - SuspendNotSupported, sshpass missing, ...
            self.log_msg("error", f"Could not run the installer: {e}")
            return None
        new = await probe_local(self.cfg.fdt.java) if conn is None else await probe_remote(conn.info, conn.cfg)
        if new and new.ok:
            self.log_msg("ok", f"Java {new.major} is now installed on {where.lower()}")
        else:
            self.log_msg("error", f"Java is still not usable on {where.lower()}: {new.problem if new else 'unknown'}")
        return new

    async def _drop_connection(self) -> None:
        conn, self.conn = self.conn, None
        if conn is None:
            return
        if self.queue.current and self.queue.current.conn is conn:
            await self.queue.stop()
        self.queue.drop_connection(conn)
        await conn.close()
        self.right.attach(None, "Not connected — press F9 to connect")
        self.log_msg("info", f"Disconnected from {conn.label}")
        self._update_titlebar()

    @work(group="conn")
    async def action_disconnect(self) -> None:
        if not self.conn:
            self.log_msg("info", "Not connected")
            return
        pending = [j for j in self.queue.jobs if j.conn is self.conn and j.state != State.DONE]
        if pending:
            choice = await self.push_screen_wait(ConfirmDialog(
                "Disconnect", f"{len(pending)} transfer(s) for this server are not finished and will be "
                "removed from the queue.\nDisconnect anyway?", [("yes", "Disconnect"), ("cancel", "Cancel")],
                danger=True))
            if choice != "yes":
                return
        await self._drop_connection()

    def action_copy(self) -> None:
        self.queue_transfer(COPY)

    def action_move(self) -> None:
        self.queue_transfer(MOVE)

    @work
    async def queue_transfer(self, action: str) -> None:
        src = self.active_panel()
        dst = self.other_panel(src)
        if not self.conn or dst.fs is None or src.fs is None:
            self.log_msg("warn", "Not connected: press F9 to connect to a server first")
            return
        sel = src.selection()
        if not sel or (len(sel.entries) == 1 and src.current_name() == UP_KEY and not src.marked):
            self.log_msg("warn", "Nothing to copy: put the cursor on a file or mark files with Insert")
            return
        direction = UP if src is self.left else DOWN
        where = f"{self.conn.label.split('://')[0]}://{self.conn.info.host}:{dst.path}" if direction == UP \
            else dst.path
        what = f'"{sel.entries[0].name}"' if len(sel.entries) == 1 else f"{len(sel.entries)} items"
        via = "FDT" if self.conn.info.is_fdt else "lftp"
        verifiable = can_verify(self.conn.info)
        verb = "move" if action == MOVE else "copy"
        extra = "\nThe source is deleted after a successful transfer." if action == MOVE else ""
        result = await self.push_screen_wait(CopyDialog(
            f"Queue {what} to {verb} ({'upload' if direction == UP else 'download'}, via {via}) to:\n{where}{extra}",
            verify=self.cfg.verify, can_verify=verifiable,
            why_not="" if verifiable else f"needs ssh; not possible over {self.conn.info.scheme}://",
            title=verb.capitalize()))
        if not result:
            return
        choice, verify = result
        self._add_jobs(src, dst, sel.dir, sel.entries, action, verify, start=choice == "start")
        src.marked.clear()
        src._render_rows(keep_cursor=True)

    def _add_jobs(self, src: FilePanel, dst: FilePanel, src_dir: str, entries: list, action: str, verify: bool,
                  start: bool) -> None:
        assert self.conn is not None
        direction = UP if src is self.left else DOWN
        for e in entries:
            self.queue.add(direction, join(src_dir, e.name), dst.path, e.name, e.is_dir, e.size, self.conn,
                           verify=verify, action=action)
        what = f'"{entries[0].name}"' if len(entries) == 1 else f"{len(entries)} items"
        verb = "move" if action == MOVE else "copy"
        self.log_msg("info", f"Queued {what} to {verb} ({'↑ upload' if direction == UP else '↓ download'})")
        if start and self.queue.start():
            self.log_msg("info", "Transfer queue started")
        elif not self.queue.running:
            self.log_msg("warn", "The queue is stopped: press P to start it")

    def on_file_panel_transfer_requested(self, msg: FilePanel.TransferRequested) -> None:
        """Double click on a file: copy it to the other panel's directory and start the queue."""
        src, dst = msg.panel, self.other_panel(msg.panel)
        if not self.conn or dst.fs is None or src.fs is None or not dst.path:
            self.log_msg("warn", "Not connected: press F9 (or double-click the remote panel) to connect first")
            return
        verify = self.cfg.verify and can_verify(self.conn.info)
        self._add_jobs(src, dst, src.path, [msg.entry], COPY, verify, start=True)
        self._show_bottom_quietly()

    def _show_bottom_quietly(self) -> None:
        """Show the transfer queue without taking focus from the panel."""
        if self._bottom_view() != "transfers":
            focused = self.focused
            self._show_bottom("transfers")
            if focused is not None:
                focused.focus()

    def on_file_panel_connect_requested(self, msg: FilePanel.ConnectRequested) -> None:
        if not isinstance(self.screen, Dialog):
            self.action_connect()

    @work
    async def action_rename(self) -> None:
        panel = self.active_panel()
        e = panel.current_entry()
        if panel.fs is None or e is None:
            return
        new = await self.push_screen_wait(InputDialog("Rename / move", f'Rename "{e.name}" to:', e.name))
        if not new or new == e.name:
            return
        dst = new if new.startswith("/") else join(panel.path, new)
        try:
            await panel.fs.rename(join(panel.path, e.name), dst)
        except Exception as ex:  # noqa: BLE001
            self.log_msg("error", f"Rename failed: {ex}")
            return
        same_dir = posixpath.dirname(dst) == panel.path
        await panel.load(panel.path, select=posixpath.basename(dst) if same_dir else None)

    @work
    async def action_mkdir(self) -> None:
        panel = self.active_panel()
        if panel.fs is None or not panel.path:
            return
        name = await self.push_screen_wait(InputDialog("Make directory", "Enter directory name:"))
        if not name:
            return
        try:
            await panel.fs.mkdir(join(panel.path, name))
        except Exception as ex:  # noqa: BLE001
            self.log_msg("error", f"Mkdir failed: {ex}")
            return
        first = name.strip("/").split("/")[0]
        await panel.load(panel.path, select=first)

    @work
    async def action_delete(self) -> None:
        panel = self.active_panel()
        sel = panel.selection()
        if not sel or panel.current_name() == UP_KEY and not panel.marked:
            return
        what = f'"{sel.entries[0].name}"' if len(sel.entries) == 1 else f"{len(sel.entries)} items"
        where = "" if panel is self.left else f" on {self.conn.label if self.conn else 'remote'}"
        choice = await self.push_screen_wait(ConfirmDialog(
            "Delete", f"Delete {what}{where}?", [("yes", "Yes"), ("cancel", "No")], danger=True))
        if choice != "yes":
            return
        for e in sel.entries:
            try:
                await sel.fs.remove(join(sel.dir, e.name), e.is_dir and not e.is_link)
            except Exception as ex:  # noqa: BLE001
                self.log_msg("error", f"Delete {e.name} failed: {ex}")
        panel.marked.clear()
        await panel.reload()

    @work
    async def action_quit(self) -> None:
        if self.queue.running:
            choice = await self.push_screen_wait(ConfirmDialog(
                "Quit", "Transfers are running. Stop them and quit?", [("yes", "Quit"), ("cancel", "Cancel")],
                danger=True))
            if choice != "yes":
                return
        await self.shutdown()
        self.exit()

    # -- themes and bookmarks -----------------------------------------------------

    @work
    async def action_settings(self) -> None:
        if isinstance(self.screen, Dialog):
            return
        current = {"theme": self.theme_name, "history": self.cfg.history,
                   "remember_servers": self.cfg.remember_servers, "verify": self.cfg.verify,
                   "show_hidden": self.left.show_hidden, "editor": self.cfg.editor}
        new = await self.push_screen_wait(SettingsDialog(list(self.cfg.themes), current))
        if not new:
            return
        self.apply_theme(new["theme"])
        self.cfg.theme = new["theme"]
        self.cfg.history = self.activity.enabled = new["history"]
        self.cfg.remember_servers = new["remember_servers"]
        self.cfg.verify = new["verify"]
        self.cfg.show_hidden = new["show_hidden"]
        self.cfg.editor = new["editor"]
        if (cmd := self.cfg.editor_command()) and not shutil.which(cmd[0]):
            self.log_msg("warn", f"Editor '{cmd[0]}' was not found on PATH")
        for p in (self.left, self.right):
            p.show_hidden = new["show_hidden"]
            p._render_rows(keep_cursor=True)
        path = self.cfg.path or CONFIG_FILE
        try:
            set_conf_value("ui", "theme", new["theme"], path)
            set_conf_value("ui", "show_hidden", new["show_hidden"], path)
            set_conf_value("history", "enabled", new["history"], path)
            set_conf_value("servers", "remember", new["remember_servers"], path)
            set_conf_value("transfer", "verify", new["verify"], path)
            set_conf_value("ui", "editor", new["editor"], path)
            self.log_msg("info", f"Settings saved to {path}")
        except OSError as e:
            self.log_msg("error", f"Could not save settings: {e}")
        self._update_bottom_title()

    def clear_saved(self, what: str) -> None:
        """Settings buttons: forget the transfer history or the remembered servers."""
        if what == "clear-history":
            self.activity.items = []
            try:
                HISTORY_LOG.unlink(missing_ok=True)
            except OSError as e:
                self.log_msg("error", f"Could not delete {HISTORY_LOG}: {e}")
                return
            self.activity_pane.sync(force=True)
            self._update_bottom_title()
            self.notify("Transfer history cleared")
        else:
            self.cfg.servers = []
            try:
                set_conf_value("servers", "recent", [], self.cfg.path or CONFIG_FILE)
            except OSError as e:
                self.log_msg("error", f"Could not save settings: {e}")
                return
            self.notify("Remembered servers cleared")

    # -- activity log -------------------------------------------------------------

    def _job_finished(self, job: Job) -> None:
        if job.started_at is None:
            return
        verified = "-" if not job.verify else {True: "yes", False: "failed", None: "no"}[job.verified]
        result = {State.DONE: "ok", State.FAILED: "failed"}.get(job.state, "stopped")
        self.activity.add(Activity(
            start=job.started_at, end=job.ended_at or job.started_at, direction=job.direction,
            action=job.action, method=job.method, server=job.conn.label, source=job.src,
            destination=job.dest_dir, size=int(job.size if job.state == State.DONE else job.transferred),
            verified=verified, result=result, error=job.error))
        self._queue_changed()

    # -- editing (F2) ---------------------------------------------------------------

    def _run_editor(self, cmd: list[str], path: str) -> bool:
        """Hand the terminal to the editor until it exits. Returns False if that isn't possible."""
        try:
            with self.suspend():
                subprocess.run([*cmd, path])
        except Exception as e:  # noqa: BLE001 - e.g. SuspendNotSupported, editor missing
            self.log_msg("error", f"Could not run editor {cmd[0]}: {e}")
            return False
        return True

    @staticmethod
    def _sha(path: str) -> str:
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()

    @work(exclusive=True, group="edit")
    async def action_edit(self) -> None:
        panel = self.active_panel()
        e = panel.current_entry()
        if panel.fs is None or e is None or e.is_dir:
            self.log_msg("warn", "F2 edits a file: put the cursor on one")
            return
        editor = self.cfg.editor_command()
        if not editor:
            self.log_msg("error", f"No editor found ({self.cfg.editor or 'nano, vim, vi'}): set one in Settings (S)")
            return
        if not shutil.which(editor[0]):
            self.log_msg("error", f"Editor '{editor[0]}' was not found: change it in Settings (S)")
            return
        if e.size > 20 * 1024 * 1024:
            ok = await self.push_screen_wait(ConfirmDialog(
                "Edit", f'"{e.name}" is {human_size(e.size)}. Open it in {editor[0]} anyway?',
                [("yes", "Edit"), ("cancel", "Cancel")]))
            if ok != "yes":
                return
        path = join(panel.path, e.name)
        if panel is self.left:
            self._run_editor(editor, path)
            await panel.reload()
            return
        if not self.conn:
            return
        tmpdir = tempfile.mkdtemp(prefix="fdtui-edit-", dir="/tmp")
        local = os.path.join(tmpdir, e.name)
        try:
            self.log_msg("info", f"Fetching {e.name} for editing")
            await self.conn.fs.get_file(path, local)
            before = self._sha(local)
            if not self._run_editor(editor, local):
                return
            if self._sha(local) == before:
                self.log_msg("info", f"{e.name} unchanged; nothing sent back")
                return
            await self.conn.fs.put_file(local, path)
            self.log_msg("ok", f"Saved {e.name} back to the server")
            await panel.reload()
        except Exception as ex:  # noqa: BLE001
            self.log_msg("error", f"Editing {e.name} failed: {ex}. Your copy is kept in {tmpdir}")
            tmpdir = ""
        finally:
            if tmpdir:
                shutil.rmtree(tmpdir, ignore_errors=True)

    # -- information (I) --------------------------------------------------------------

    @work(exclusive=True, group="info")
    async def action_info(self) -> None:
        """Name, full path, number of files and total size of the directory under the cursor
        (or of the panel's directory on ".."); for a file, its details."""
        if isinstance(self.screen, Dialog):
            return
        panel = self.active_panel()
        if panel.fs is None or not panel.path:
            return
        remote = panel is self.right
        name = panel.current_name()
        e = panel.current_entry()
        path = panel.path if name in (None, UP_KEY) else join(panel.path, name)
        base = posixpath.basename(path.rstrip("/")) or "/"
        rows = [("Name", base), ("Full path", path)]
        if remote and self.conn:
            rows.append(("Server", self.conn.label))
        if e and not e.is_dir:
            rows += [("Size", f"{human_size(e.size)} ({e.size:,} bytes)"), ("Modified", e.mtime)]
            if e.perms:
                rows.append(("Permissions", e.perms))
            if e.is_link:
                rows.append(("Link to", e.link_target or "?"))
            self.push_screen(InfoDialog("File information", rows))
            return

        task: asyncio.Task | None = None
        dialog = InfoDialog("Directory information", rows + [("Files", "counting…")],
                            on_close=lambda: task and task.cancel())
        self.push_screen(dialog)
        conn = self.conn
        if not remote:
            coro = asyncio.to_thread(local_tree_info, path)
        elif conn and conn.info.uses_ssh:
            coro = self._remote_info(conn, path)
        else:
            coro = fs_tree_info(panel.fs, path)
        task = asyncio.ensure_future(coro)
        try:
            t: TreeInfo = await task
        except asyncio.CancelledError:
            return
        except Exception as ex:  # noqa: BLE001
            dialog.set_rows(rows + [("Error", str(ex))])
            return
        rows += [("Files", f"{t.files:,}"), ("Directories", f"{t.dirs:,}")]
        if t.links:
            rows.append(("Symlinks", f"{t.links:,} (not followed)"))
        rows.append(("Total size", f"{human_size(t.size)} ({t.size:,} bytes)"))
        if t.disk is not None:
            rows.append(("Disk usage", f"{human_size(t.disk)} (du -sh)"))
        if t.errors:
            rows.append(("Unreadable", f"{len(t.errors)}: {t.errors[0]}"))
        dialog.set_rows(rows)

    @staticmethod
    async def _local_dir_size(path: str) -> int:
        return (await asyncio.to_thread(local_tree_info, path)).size

    async def _remote_dir_size(self, conn: Connection, path: str) -> int:
        """Total bytes under a remote directory: counted on the server over ssh if possible, else lftp du."""
        if conn.info.uses_ssh:
            try:
                return (await remote_tree_info_ssh(conn.info, conn.cfg, path)).size
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - no ssh: fall back to lftp
                pass
        size = await conn.fs.size(path)
        if size is None:
            raise OSError(f"can't get the size of {path}")
        return size

    async def _remote_info(self, conn: Connection, path: str) -> TreeInfo:
        try:
            return await remote_tree_info_ssh(conn.info, conn.cfg, path)
        except asyncio.CancelledError:
            raise
        except Exception as ex:  # noqa: BLE001 - no ssh access: list through lftp instead
            self.log_msg("info", f"Counting over ssh failed ({ex}); listing through lftp instead")
            return await fs_tree_info(conn.fs, path)

    def _here(self) -> tuple[str | None, str]:
        """Location of the active panel for a bookmark: a local path or a URL, and a default name."""
        panel = self.active_panel()
        if not panel.path or panel.fs is None:
            return None, ""
        name = posixpath.basename(panel.path.rstrip("/")) or "/"
        if panel is self.left:
            return panel.path, name
        if not self.conn:
            return None, ""
        base = self.conn.info.display(with_path=False)
        return base + panel.path, f"{self.conn.info.host}:{name}"

    @work
    async def action_bookmarks(self) -> None:
        if isinstance(self.screen, Dialog):
            return
        here, name = self._here()
        bm: Bookmark | None = await self.push_screen_wait(BookmarksDialog(here, name))
        if bm:
            await self.go_bookmark(bm)

    async def go_bookmark(self, bm: Bookmark) -> None:
        if not bm.is_remote:
            if await self.left.load(bm.location):
                self.left.focus_table()
            return
        try:
            info = parse_url(bm.location)
        except URLError as e:
            self.log_msg("error", f"Bad bookmark '{bm.name}': {e}")
            return
        c = self.conn.info if self.conn else None
        same = c and (c.scheme, c.user, c.host, c.port) == (info.scheme, info.user, info.host, info.port)
        if same:
            if await self.right.load(info.path or "/"):
                self.right.focus_table()
        else:
            self.do_connect(info)

    async def on_unmount(self) -> None:
        await self.shutdown()

    async def shutdown(self) -> None:
        if self.jar_task and not self.jar_task.done():
            self.jar_task.cancel()
        await self.queue.stop()
        if self.conn:
            conn, self.conn = self.conn, None
            await conn.close()

    # -- transfer pane actions ----------------------------------------------------

    def on_transfer_table_job_action(self, msg: TransferTable.JobAction) -> None:
        job: Job | None = next((j for j in self.queue.jobs if j.id == msg.job_id), None)
        if msg.action == "clear":
            self.queue.clear_finished()
        elif job and msg.action == "remove":
            if not self.queue.remove(job):
                self.log_msg("warn", "Can't remove the running job; stop the queue first (P)")
        elif job and msg.action == "retry":
            self.queue.requeue(job)
        elif job and msg.action == "priority":
            self.set_job_priority(job, msg.value)


def main() -> None:
    from .urls import URLError, parse_url

    ap = argparse.ArgumentParser(prog="fdtui", description="Two-panel file manager: lftp browsing, FDT transfers")
    ap.add_argument("url", nargs="?", help="connect on start, e.g. fdt://user@host or sftp://user@host")
    ap.add_argument("-d", "--dir", help="starting local directory (default: current directory)")
    ap.add_argument("--version", action="version", version=f"fdtui {__version__}")
    args = ap.parse_args()
    try:
        cfg = load_config()
    except (ValueError, OSError) as e:
        raise SystemExit(f"fdtui: bad config: {e}") from None
    info = None
    if args.url:
        try:
            info = parse_url(args.url)
        except URLError as e:
            raise SystemExit(f"fdtui: {e}") from None
    FdtuiApp(cfg, info, os.path.abspath(args.dir) if args.dir else None).run()
