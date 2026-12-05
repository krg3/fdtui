"""fdtui main application."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import posixpath
import shlex
import shutil
import subprocess
import tempfile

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
from .jar import ensure_local_jar
from .remote_setup import find_remote_jar, remote_has_java, upload_jar
from .themes import DEFAULT_THEME, THEMES, css_variables, textual_theme
from .transfer import COPY, DOWN, MOVE, UP, Job, State, TransferQueue
from .ui.bottom import ActivityPane, FKeyBar, MessageLog, TransferPane, TransferTable
from .ui.dialogs import (BookmarksDialog, ConfirmDialog, ConnectDialog, CopyDialog, Dialog, HelpScreen,
                         InputDialog, JarUploadDialog, SettingsDialog)
from .ui.panel import UP_KEY, FilePanel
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
    MessageLog { background: $fd-panel-bg; scrollbar-background: $fd-panel-bg; scrollbar-color: $fd-scrollbar;
                 scrollbar-size-vertical: 1; }

    FKeyBar { height: 1; background: $fd-fkey-num-bg; }
    FKey { width: 1fr; height: 1; background: $fd-fkey-num-bg; }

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
        Binding("f2", "edit", "Edit"),
        Binding("f3", "priority(1)", "Lower priority"),
        Binding("f4", "priority(-1)", "Raise priority"),
        Binding("f5", "copy", "Copy"),
        Binding("f6", "move", "Move"),
        Binding("f7", "mkdir", "Mkdir"),
        Binding("f8", "delete", "Delete"),
        Binding("f9", "connect", "Connect"),
        Binding("f10,ctrl+q", "quit", "Quit", priority=True),
        Binding("f18", "rename", "Rename", show=False),  # Shift+F6
        Binding("a,A", "show_activity", "Activity", show=False),
        Binding("t,T", "show_transfers", "Transfers", show=False),
        Binding("s,S", "settings", "Settings", show=False),
        Binding("p,P", "toggle_queue", "Start/stop queue", show=False),
        Binding("ctrl+r", "rescan", "Rescan", show=False),
        Binding("ctrl+h", "toggle_hidden", "Hidden", show=False),
        Binding("ctrl+d", "disconnect", "Disconnect", show=False),
        Binding("tab", "switch_panel", "Switch", show=False, priority=True),
        Binding("ctrl+backslash,ctrl+b", "bookmarks", "Bookmarks", show=False),
    ]

    def __init__(self, cfg: Config, start_url: ConnInfo | None = None, start_dir: str | None = None):
        super().__init__()
        self.cfg = cfg
        self.start_url = start_url
        self.start_dir = start_dir or os.getcwd()
        self.conn: Connection | None = None
        self.queue = TransferQueue(self._queue_changed, self.log_msg, self._job_finished)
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
        if isinstance(self.screen, Dialog) and action in own:
            return False
        return True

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
        self.left.attach(LocalFS())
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

    def _update_titlebar(self) -> None:
        remote = self.conn.label if self.conn else "not connected"
        mode = "  [FDT transfers]" if self.conn and self.conn.info.is_fdt else ""
        self.query_one("#titlebar", Static).update(f"fdtui {__version__}   Local ⇄ {remote}{mode}")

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

    def action_switch_panel(self) -> None:
        if isinstance(self.screen, Dialog):
            self.screen.focus_next()
            return
        target = self.active_panel()
        box = self.query_one("#transfers-box")
        if self.focused is not None and box in self.focused.ancestors_with_self:
            target.focus_table()
        else:
            self.other_panel(target).focus_table()

    def _show_bottom(self, view: str) -> None:
        if isinstance(self.screen, Dialog):
            return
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

    def action_priority(self, delta: int) -> None:
        """F3/F4: move the job highlighted in the transfer queue later/earlier."""
        t = self.transfers
        if not self.queue.jobs or t.row_count == 0:
            self.log_msg("info", "The transfer queue is empty")
            return
        job = self.queue.jobs[min(t.cursor_row, len(self.queue.jobs) - 1)]
        if self.queue.move(job, delta):
            t.sync()
            t.move_cursor(row=self.queue.jobs.index(job), animate=False)
        if self._bottom_view() != "transfers":
            self._show_bottom("transfers")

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
            problem = self.cfg.check_fdt()
            if problem:
                self.log_msg("error", f"Can't use fdt://: {problem}")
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
        self.right.attach(conn.fs)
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
        if await remote_has_java(conn) is False:
            self.log_msg("warn", f"'{self.cfg.fdt.remote_java}' was not found on the server; FDT needs Java there "
                                 "(or set remote_java in fdtui.conf)")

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
        for e in sel.entries:
            self.queue.add(direction, join(sel.dir, e.name), dst.path, e.name, e.is_dir, e.size, self.conn,
                           verify=verify, action=action)
        src.marked.clear()
        src._render_rows(keep_cursor=True)
        self.log_msg("info", f"Queued {what} to {verb} ({'↑ upload' if direction == UP else '↓ download'})")
        if choice == "start" and self.queue.start():
            self.log_msg("info", "Transfer queue started")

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
                   "show_hidden": self.left.show_hidden}
        new = await self.push_screen_wait(SettingsDialog(list(self.cfg.themes), current))
        if not new:
            return
        self.apply_theme(new["theme"])
        self.cfg.theme = new["theme"]
        self.cfg.history = self.activity.enabled = new["history"]
        self.cfg.remember_servers = new["remember_servers"]
        self.cfg.verify = new["verify"]
        self.cfg.show_hidden = new["show_hidden"]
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

    def _editor(self) -> list[str] | None:
        for var in ("VISUAL", "EDITOR"):
            if os.environ.get(var):
                return shlex.split(os.environ[var])
        for name in ("nano", "vim", "vi", "mcedit"):
            if shutil.which(name):
                return [name]
        return None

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
        editor = self._editor()
        if not editor:
            self.log_msg("error", "No editor found: set $EDITOR")
            return
        if e.size > 20 * 1024 * 1024:
            ok = await self.push_screen_wait(ConfirmDialog(
                "Edit", f'"{e.name}" is {e.size // (1024 * 1024)} MB. Open it in {editor[0]} anyway?',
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
                self.log_msg("warn", "Can't remove the running job; stop the queue first (F2)")
        elif job and msg.action == "retry":
            self.queue.requeue(job)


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
