"""Modal dialogs in Midnight Commander style: gray boxes with double borders."""

from __future__ import annotations

import shutil

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.suggester import SuggestFromList
from textual.widgets import Button, Checkbox, Input, Label, OptionList, ProgressBar, Static
from textual.widgets.option_list import Option

from ..config import DEFAULT_EDITORS, Bookmark, load_bookmarks, save_bookmarks
from ..transfer import human_size
from ..urls import ConnInfo, URLError, parse_url


class Dialog(ModalScreen):
    BINDINGS = [Binding("escape", "cancel", "Cancel", show=False)]
    DEFAULT_CLASSES = "dialog-screen"

    def action_cancel(self) -> None:
        self.dismiss(None)


class ConfirmDialog(Dialog):
    """Question with buttons. Dismisses with the chosen button id, or None."""

    BINDINGS = [
        Binding("left,up", "app.focus_previous", "Previous", show=False),
        Binding("right,down", "app.focus_next", "Next", show=False),
    ]

    def __init__(self, title: str, message: str | Text, buttons: list[tuple[str, str]], danger: bool = False):
        super().__init__()
        self.title_text = title
        self.message = message
        self.buttons = buttons
        self.danger = danger

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog" + (" danger" if self.danger else "")) as box:
            box.border_title = f" {self.title_text} "
            yield Static(self.message, classes="dialog-message")
            with Horizontal(classes="dialog-buttons"):
                for i, (bid, label) in enumerate(self.buttons):
                    yield Button(Text(f"[ {label} ]"), id=bid, classes="default" if i == 0 else "")

    def on_mount(self) -> None:
        self.query_one(Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id if event.button.id != "cancel" else None)


class InputDialog(Dialog):
    """One-line text prompt. Dismisses with the text, or None."""

    def __init__(self, title: str, prompt: str, value: str = ""):
        super().__init__()
        self.title_text = title
        self.prompt = prompt
        self.value = value

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog") as box:
            box.border_title = f" {self.title_text} "
            yield Label(self.prompt)
            yield Input(value=self.value, id="value")
            with Horizontal(classes="dialog-buttons"):
                yield Button(Text("[ OK ]"), id="ok", classes="default")
                yield Button(Text("[ Cancel ]"), id="cancel")

    def on_mount(self) -> None:
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._finish()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "ok":
            self._finish()
        else:
            self.dismiss(None)

    def _finish(self) -> None:
        value = self.query_one("#value", Input).value.strip()
        self.dismiss(value or None)


class ConnectDialog(Dialog):
    """F9: enter a URL. Dismisses with a ConnInfo, or None.

    Servers used before are listed under the URL and filtered as you type
    (Down moves into the list, Enter connects). The best match is also
    offered inline; Right arrow accepts it.
    """

    def __init__(self, servers: list[str], initial: str | None = None, error: str = ""):
        super().__init__()
        self.servers = servers
        self.initial = initial if initial is not None else ""
        self.error = error

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog connect") as box:
            box.border_title = " Connect to server "
            yield Label("URL:")
            yield Input(
                value=self.initial,
                placeholder="fdt://user@host:22/path",
                suggester=SuggestFromList(self.servers, case_sensitive=False),
                id="url",
            )
            yield OptionList(id="servers")
            yield Label("Password (leave empty for ssh keys / agent):")
            yield Input(password=True, id="password")
            yield Static(
                Text.assemble(
                    ("fdt://user@host[:ssh-port][/path]", "bold"), "\n    browse over SFTP, transfer with FDT\n",
                    ("sftp:// ftp:// ftps:// fish:// http:// https://", "bold"), "\n    browse and transfer with lftp",
                ),
                classes="dialog-help",
            )
            yield Static(self.error, id="error", classes="dialog-error")
            with Horizontal(classes="dialog-buttons"):
                yield Button(Text("[ Connect ]"), id="ok", classes="default")
                yield Button(Text("[ Cancel ]"), id="cancel")

    def on_mount(self) -> None:
        self._filter(self.initial)
        # After a failed attempt the URL is usually right and a password is missing.
        self.query_one("#password" if self.error else "#url", Input).focus()

    def _filter(self, text: str) -> None:
        ol = self.query_one("#servers", OptionList)
        ol.clear_options()
        t = text.strip().lower()
        matches = [u for u in self.servers if t in u.lower()] if t else list(self.servers)
        for u in matches[:8]:
            ol.add_option(Option(u, id=u))
        ol.display = bool(matches)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "url":
            self._filter(event.value)

    def on_key(self, event) -> None:
        ol = self.query_one("#servers", OptionList)
        if event.key == "down" and self.focused is self.query_one("#url") and ol.display:
            ol.focus()
            ol.highlighted = 0
            event.stop()
        elif event.key == "up" and self.focused is ol and ol.highlighted in (0, None):
            self.query_one("#url").focus()
            event.stop()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.query_one("#url", Input).value = str(event.option.id)
        self._finish()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._finish()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "ok":
            self._finish()
        else:
            self.dismiss(None)

    def _finish(self) -> None:
        url = self.query_one("#url", Input).value
        pw = self.query_one("#password", Input).value
        try:
            info: ConnInfo = parse_url(url, pw or None)
        except URLError as e:
            self.query_one("#error", Static).update(str(e))
            return
        self.dismiss(info)


class CopyDialog(Dialog):
    """F5: confirm queuing a copy. Dismisses with (button id, verify) or None."""

    BINDINGS = [
        Binding("left", "app.focus_previous", "Previous", show=False),
        Binding("right", "app.focus_next", "Next", show=False),
    ]

    def __init__(self, message: str, verify: bool, can_verify: bool, why_not: str = "", title: str = "Copy"):
        super().__init__()
        self.title_text = title
        self.message = message
        self.verify = verify and can_verify
        self.can_verify = can_verify
        self.why_not = why_not

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog") as box:
            box.border_title = f" {self.title_text} "
            yield Static(self.message, classes="dialog-message")
            label = "Verify with sha256 after transfer"
            if not self.can_verify:
                label += f" ({self.why_not})"
            yield Checkbox(label, self.verify, id="verify", disabled=not self.can_verify)
            with Horizontal(classes="dialog-buttons"):
                yield Button(Text("[ Queue & start ]"), id="start", classes="default")
                yield Button(Text("[ Queue ]"), id="queue")
                yield Button(Text("[ Cancel ]"), id="cancel")

    def on_mount(self) -> None:
        self.query_one("#start", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(None)
        else:
            self.dismiss((event.button.id, self.query_one("#verify", Checkbox).value))


class SettingsDialog(Dialog):
    """S: theme and options. Moving through the themes previews them.

    Dismisses with a dict of the new settings, or None (theme reverted).
    """

    def __init__(self, themes: list[str], current: dict):
        super().__init__()
        self.themes = themes
        self.current = current

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog settings") as box:
            box.border_title = " Settings "
            yield Label("Theme:")
            yield OptionList(*[Option(n, id=n) for n in self.themes], id="theme-list")
            yield Label("")
            yield Checkbox("Keep transfer history (history.log)", self.current["history"], id="history")
            yield Checkbox("Remember servers for autocomplete", self.current["remember_servers"], id="remember")
            yield Checkbox("Verify with sha256 by default", self.current["verify"], id="verify")
            yield Checkbox("Show hidden files", self.current["show_hidden"], id="hidden")
            found = [n for n in DEFAULT_EDITORS if shutil.which(n)]
            yield Label("Editor (F2), empty for nano, else vim, else vi:")
            yield Input(self.current["editor"], placeholder=f"auto: {found[0] if found else 'none found'}",
                        id="editor")
            with Horizontal(classes="dialog-buttons"):
                yield Button(Text("[ Clear history ]"), id="clear-history")
                yield Button(Text("[ Forget servers ]"), id="clear-servers")
            with Horizontal(classes="dialog-buttons"):
                yield Button(Text("[ Save ]"), id="save", classes="default")
                yield Button(Text("[ Cancel ]"), id="cancel")

    def on_mount(self) -> None:
        ol = self.query_one(OptionList)
        theme = self.current["theme"]
        ol.highlighted = self.themes.index(theme) if theme in self.themes else 0
        ol.focus()

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        self.app.apply_theme(event.option.id)  # type: ignore[attr-defined]

    def _values(self) -> dict:
        ol = self.query_one(OptionList)
        return {
            "theme": self.themes[ol.highlighted or 0],
            "history": self.query_one("#history", Checkbox).value,
            "remember_servers": self.query_one("#remember", Checkbox).value,
            "verify": self.query_one("#verify", Checkbox).value,
            "show_hidden": self.query_one("#hidden", Checkbox).value,
            "editor": self.query_one("#editor", Input).value.strip(),
        }

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.query_one("#history", Checkbox).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(self._values())

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id
        if bid == "save":
            self.dismiss(self._values())
        elif bid in ("clear-history", "clear-servers"):
            self.app.clear_saved(bid)  # type: ignore[attr-defined]
        else:
            self.action_cancel()

    def action_cancel(self) -> None:
        self.app.apply_theme(self.current["theme"])  # type: ignore[attr-defined]
        self.dismiss(None)


class JarUploadDialog(Dialog):
    """Progress of copying fdt.jar to a server. The app dismisses it; Cancel calls ``on_cancel``."""

    def __init__(self, target: str, on_cancel):
        super().__init__()
        self.target = target
        self.on_cancel = on_cancel

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog") as box:
            box.border_title = " Installing fdt.jar on the server "
            yield Static(f"The server has no fdt.jar. Copying it over sftp to:\n{self.target}",
                         classes="dialog-message")
            yield ProgressBar(total=None, show_eta=True, id="jar-progress")
            yield Static("", id="jar-bytes", classes="dialog-help")
            with Horizontal(classes="dialog-buttons"):
                yield Button(Text("[ Cancel ]"), id="cancel", classes="default")

    def set_progress(self, sent: int, total: int) -> None:
        try:
            self.query_one(ProgressBar).update(total=total, progress=sent)
            self.query_one("#jar-bytes", Static).update(f"{human_size(sent)} of {human_size(total)}")
        except Exception:  # noqa: BLE001 - dialog already closed
            pass

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.on_cancel()

    def action_cancel(self) -> None:
        self.on_cancel()


class InfoDialog(Dialog):
    """I: facts about a file or directory, as label/value rows. ``set_rows`` updates them
    (the app fills in counts as they arrive); closing calls ``on_close``."""

    def __init__(self, title: str, rows: list[tuple[str, str]], on_close=None):
        super().__init__()
        self.title_text = title
        self.rows = rows
        self.on_close = on_close

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog info") as box:
            box.border_title = f" {self.title_text} "
            yield Static(self._render_rows(), id="info-rows", classes="dialog-message")
            with Horizontal(classes="dialog-buttons"):
                yield Button(Text("[ Close ]"), id="close", classes="default")

    def on_mount(self) -> None:
        self.query_one(Button).focus()

    def _render_rows(self) -> Text:
        w = max((len(k) for k, _ in self.rows), default=0) + 2
        t = Text()
        for i, (k, v) in enumerate(self.rows):
            if i:
                t.append("\n")
            t.append(f"{k}:".ljust(w), style="bold")
            t.append(v)
        return t

    def set_rows(self, rows: list[tuple[str, str]]) -> None:
        self.rows = rows
        try:
            self.query_one("#info-rows", Static).update(self._render_rows())
        except Exception:  # noqa: BLE001 - dialog already closed
            pass

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.action_cancel()

    def action_cancel(self) -> None:
        if self.on_close:
            self.on_close()
        self.dismiss(None)


class BookmarksDialog(Dialog):
    """Ctrl+\\: the directory hotlist. Dismisses with the Bookmark to go to, or None.

    ``here`` is the location of the active panel (a local path or a URL), offered by "Add".
    """

    BINDINGS = [
        Binding("a,insert", "add", "Add", show=False),
        Binding("delete,d", "remove", "Remove", show=False),
    ]

    def __init__(self, here: str | None, here_name: str):
        super().__init__()
        self.here = here
        self.here_name = here_name
        self.items: list[Bookmark] = load_bookmarks()

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog bookmarks") as box:
            box.border_title = " Bookmarks "
            yield OptionList(id="bm-list")
            yield Static("", id="bm-empty", classes="dialog-help")
            with Vertical(id="bm-add"):
                yield Label("", id="bm-add-label")
                yield Input(id="bm-name", placeholder="name")
            yield Static("Enter: go   A/Insert: add current directory   Del: remove   Esc: close",
                         classes="dialog-help")

    def on_mount(self) -> None:
        self.query_one("#bm-add").display = False
        self._fill()
        self.query_one(OptionList).focus()

    def _fill(self, highlight: int | None = None) -> None:
        ol = self.query_one(OptionList)
        ol.clear_options()
        width = max((len(b.name) for b in self.items), default=0)
        for b in self.items:
            kind = "remote" if b.is_remote else "local "
            ol.add_option(Option(Text.assemble((b.name.ljust(width), "bold"), f"  {kind}  {b.location}")))
        self.query_one("#bm-empty", Static).update(
            "" if self.items else "No bookmarks yet. Press A to bookmark the current directory.")
        if self.items:
            ol.highlighted = min(highlight or 0, len(self.items) - 1)

    def action_add(self) -> None:
        if not self.here:
            self.notify("Nothing to bookmark here", severity="warning")
            return
        self.query_one("#bm-add").display = True
        self.query_one("#bm-add-label", Label).update(f"Bookmark {self.here} as:")
        name = self.query_one("#bm-name", Input)
        name.value = self.here_name
        name.focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        name = event.value.strip()
        if name and self.here:
            self.items = [b for b in self.items if b.name != name] + [Bookmark(name, self.here)]
            save_bookmarks(self.items)
        self.query_one("#bm-add").display = False
        self._fill(highlight=len(self.items) - 1)
        self.query_one(OptionList).focus()

    def action_remove(self) -> None:
        if self.focused is not self.query_one(OptionList):
            return
        idx = self.query_one(OptionList).highlighted
        if idx is None or not self.items:
            return
        del self.items[idx]
        save_bookmarks(self.items)
        self._fill(highlight=idx)

    def action_cancel(self) -> None:
        if self.query_one("#bm-add").display:
            self.query_one("#bm-add").display = False
            self.query_one(OptionList).focus()
            return
        self.dismiss(None)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(self.items[event.option_index])


HELP_TEXT = """\
[b]Function keys[/b]
  F1, ?  this help
  F2  edit the file in nano (else vim, else vi; change it in Settings). A remote
      file is fetched to /tmp and sent back when the editor closes, if it changed.
  F3  lower the highlighted transfer's priority (1-5)      F4  raise it
  F5  queue a copy to the other panel
  F6  queue a move (copy, then delete the source)
  F7  make directory      F8  delete      F9  connect to a server      F10  quit
  F11 fewer / F12 more sftp threads (only with sftp://): connections per file
      for downloads (lftp pget), shown in the title bar; 2 to start with

[b]Panels[/b]
  Tab, Shift+Tab  next / previous pane: local, remote, then the bottom pane
  Enter           open directory          Backspace   parent directory
  Home, End       first / last entry
  Insert          mark / unmark and move down (Space too); the bottom border
                  shows the number of dirs and files marked and their total size
  + - *           mark all files / unmark all / invert marks
  Ctrl+F, /       search: typing narrows the list (*.txt style wildcards work);
                  while typing, arrows and PgUp/PgDn move, Insert marks, F5 copies;
                  Enter or Ctrl+F keeps the filter, Esc clears it
  Shift+F6        rename          Ctrl+R   rescan       Ctrl+H   show dot files
  Ctrl+\\ Ctrl+B   bookmarks       Ctrl+D   disconnect
  I               information: full path, number of files, total size (du -sh)

[b]Mouse[/b]
  Click a file or a pane to move there; click the F-key bar to run a key.
  Double-click a directory to open it, a file to copy it to the other panel
  (the queue starts), the disconnected remote panel to connect. Wheel scrolls.

[b]Bottom pane[/b]
  T  transfer queue        A  activity log (finished transfers)     S  settings
  P  start / stop the queue          Home, End, Ctrl+F (search) work here too
  In the queue:  1-5  priority: higher runs sooner (new jobs get 3). 5 pauses
                      the running transfer and starts this one at once.
                 Delete, F8  remove job    R  retry    C  clear finished jobs

[b]Connecting[/b] (F9)
  fdt://me@hpc.example.org            browse over SFTP, transfer with FDT
  fdt://me@hpc.example.org:2222/data  ... ssh port 2222, start in /data
  sftp://me@host/home/me              browse and transfer with lftp
  ftp://ftp.example.org/pub           anonymous FTP
  ftps://me@host  fish://me@host  https://host/files/
  me@host                             same as sftp://me@host
  Servers you used before are listed as you type: Down to pick, Enter to connect.
  Leave the password empty to use ssh keys or the agent.

[b]FDT[/b]
  On connecting with fdt://, fdtui checks for fdt.jar on the server (default
  ~/.config/fdtui/fdt.jar) and copies its own over sftp if it is missing.
  FDT needs Java 8+ on both sides: if either has none, fdtui shows the package
  for that system and can install it. Each copy is handed to FDT, one at a time.
  FDT can't keep directory structure, so a directory is sent as one FDT run per
  sub-directory.

[b]Verification[/b]
  Tick "Verify with sha256" in the F5/F6 dialog. Every file is hashed on both
  sides after the copy (sha256sum or shasum on the server, over ssh), so this works
  for sftp://, fish:// and fdt://. A move only deletes the source once the copy
  is verified.

[b]Files[/b]  in ~/.config/fdtui/
  fdtui.conf   settings, themes, recent servers      fdt.jar     FDT
  history.log  transfer history (optional)           bookmarks   bookmarks
"""


class HelpScreen(Dialog):
    BINDINGS = [Binding("escape,f1,q,enter", "cancel", "Close", show=False)]

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog help") as box:
            box.border_title = " Help "
            with VerticalScroll():
                yield Static(HELP_TEXT)
            with Horizontal(classes="dialog-buttons"):
                yield Button(Text("[ Close ]"), id="cancel", classes="default")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(None)
