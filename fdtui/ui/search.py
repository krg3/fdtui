"""Search (Ctrl+F or "/"): a one-line filter that narrows the rows of the pane it belongs to."""

from __future__ import annotations

import fnmatch

from textual.binding import Binding
from textual.message import Message
from textual.widgets import Input


def matches(name: str, pattern: str) -> bool:
    """Case-insensitive. A plain pattern matches anywhere in the name; one with
    * ? or [ is a shell-style wildcard for the whole name (e.g. *.txt)."""
    if not pattern:
        return True
    name, pattern = name.lower(), pattern.lower()
    if any(c in pattern for c in "*?["):
        return fnmatch.fnmatchcase(name, pattern)
    return pattern in name


class SearchBar(Input):
    """Hidden until Ctrl+F or "/" opens it. Typing filters live (Input.Changed bubbles to
    the pane). While it is open, the arrow keys, Page Up/Down and Insert act on the list
    (Navigate), so you can move and mark without leaving it. Enter or Ctrl+F keeps the
    filter and returns to the list; Escape clears it."""

    DEFAULT_CSS = """
    SearchBar { display: none; height: 1; border: none; padding: 0 1; }
    SearchBar.-open { display: block; }
    SearchBar:focus { border: none; }
    """

    BINDINGS = [
        Binding("escape", "close(True)", "Clear", show=False),
        Binding("ctrl+f", "close(False)", "Keep", show=False),
        Binding("up", "navigate('cursor_up')", "Up", show=False),
        Binding("down", "navigate('cursor_down')", "Down", show=False),
        Binding("pageup", "navigate('page_up')", "Page up", show=False),
        Binding("pagedown", "navigate('page_down')", "Page down", show=False),
        Binding("insert", "navigate('toggle_mark')", "Mark", show=False),
    ]

    class Closed(Message):
        def __init__(self, bar: SearchBar, clear: bool):
            super().__init__()
            self.bar = bar
            self.clear = clear

    class Navigate(Message):
        """A list key pressed in the bar: cursor_up, cursor_down, page_up, page_down or toggle_mark."""

        def __init__(self, bar: SearchBar, action: str):
            super().__init__()
            self.bar = bar
            self.action = action

    def __init__(self, **kw):
        super().__init__(placeholder="search: type to narrow · ↑↓ move · Ins marks · Enter keeps · Esc clears",
                         **kw)

    @property
    def is_open(self) -> bool:
        return self.has_class("-open")

    def open(self, value: str = "") -> None:
        self.value = value
        self.add_class("-open")
        self.focus()
        self.cursor_position = len(value)

    def hide(self) -> None:
        self.remove_class("-open")

    def action_navigate(self, action: str) -> None:
        self.post_message(self.Navigate(self, action))

    def action_close(self, clear: bool) -> None:
        self.post_message(self.Closed(self, clear))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.post_message(self.Closed(self, False))
