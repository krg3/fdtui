"""Color themes. Each palette drives both the Textual CSS and the Rich styles of rows."""

from __future__ import annotations

from dataclasses import dataclass, fields, replace

from textual.theme import Theme


@dataclass(frozen=True)
class Palette:
    # panels
    panel_bg: str
    panel_fg: str
    border: str
    title_fg: str
    header: str  # column headings
    dir: str
    exec: str
    link: str
    marked: str
    cursor_bg: str
    cursor_fg: str
    scrollbar: str
    # bars
    bar_bg: str  # title bar, F-key labels, active panel title
    bar_fg: str
    fkey_num_bg: str
    fkey_num_fg: str
    # dialogs
    dialog_bg: str
    dialog_fg: str
    dialog_dim: str
    input_bg: str
    input_fg: str
    button_focus_bg: str
    button_focus_fg: str
    danger_bg: str
    danger_fg: str
    # messages and progress
    ok: str
    warn: str
    error: str
    dim: str
    progress: str
    progress_empty: str
    dark: bool = True


THEMES: dict[str, Palette] = {
    # Midnight Commander's classic look.
    "dark-blue": Palette(
        panel_bg="#0000aa", panel_fg="#c0c0c0", border="#aaaaaa", title_fg="#ffffff", header="#ffff55",
        dir="#ffffff", exec="#55ff55", link="#55ffff", marked="#ffff55",
        cursor_bg="#00aaaa", cursor_fg="#000000", scrollbar="#00aaaa",
        bar_bg="#00aaaa", bar_fg="#000000", fkey_num_bg="#000000", fkey_num_fg="#ffffff",
        dialog_bg="#aaaaaa", dialog_fg="#000000", dialog_dim="#000055", input_bg="#00aaaa", input_fg="#000000",
        button_focus_bg="#00aaaa", button_focus_fg="#000000", danger_bg="#aa0000", danger_fg="#ffffff",
        ok="#55ff55", warn="#ffff55", error="#ff5555", dim="#5555ff", progress="#55ffff",
        progress_empty="#5555ff",
    ),
    "burnt-orange": Palette(
        panel_bg="#241812", panel_fg="#e6d2c0", border="#a8592a", title_fg="#ffe0c2", header="#ff9a4d",
        dir="#ffc58f", exec="#b5d36b", link="#7fc8c0", marked="#ffe066",
        cursor_bg="#cc5500", cursor_fg="#1a0f08", scrollbar="#cc5500",
        bar_bg="#cc5500", bar_fg="#1a0f08", fkey_num_bg="#120b07", fkey_num_fg="#ffe0c2",
        dialog_bg="#e8c39e", dialog_fg="#2a1408", dialog_dim="#6b3a1a", input_bg="#f4dcc2", input_fg="#2a1408",
        button_focus_bg="#cc5500", button_focus_fg="#ffffff", danger_bg="#8b1e0e", danger_fg="#ffe0c2",
        ok="#b5d36b", warn="#ffcc33", error="#ff6b4a", dim="#8a6a55", progress="#ff8c33",
        progress_empty="#5a3a28",
    ),
    # Ethan Schoonover's Solarized (dark), with Solarized light dialogs.
    "solarized": Palette(
        panel_bg="#002b36", panel_fg="#839496", border="#586e75", title_fg="#93a1a1", header="#b58900",
        dir="#93a1a1", exec="#859900", link="#2aa198", marked="#cb4b16",
        cursor_bg="#268bd2", cursor_fg="#fdf6e3", scrollbar="#268bd2",
        bar_bg="#073642", bar_fg="#93a1a1", fkey_num_bg="#002b36", fkey_num_fg="#b58900",
        dialog_bg="#eee8d5", dialog_fg="#073642", dialog_dim="#657b83", input_bg="#fdf6e3", input_fg="#073642",
        button_focus_bg="#268bd2", button_focus_fg="#fdf6e3", danger_bg="#dc322f", danger_fg="#fdf6e3",
        ok="#859900", warn="#b58900", error="#dc322f", dim="#586e75", progress="#2aa198",
        progress_empty="#073642",
    ),
    "dracula": Palette(
        panel_bg="#282a36", panel_fg="#f8f8f2", border="#6272a4", title_fg="#f8f8f2", header="#ff79c6",
        dir="#bd93f9", exec="#50fa7b", link="#8be9fd", marked="#f1fa8c",
        cursor_bg="#bd93f9", cursor_fg="#282a36", scrollbar="#6272a4",
        bar_bg="#44475a", bar_fg="#f8f8f2", fkey_num_bg="#21222c", fkey_num_fg="#ff79c6",
        dialog_bg="#44475a", dialog_fg="#f8f8f2", dialog_dim="#a4b0d8", input_bg="#282a36", input_fg="#f8f8f2",
        button_focus_bg="#bd93f9", button_focus_fg="#282a36", danger_bg="#ff5555", danger_fg="#282a36",
        ok="#50fa7b", warn="#ffb86c", error="#ff5555", dim="#6272a4", progress="#8be9fd",
        progress_empty="#44475a",
    ),
}

DEFAULT_THEME = "dark-blue"
PALETTE_KEYS = [f.name for f in fields(Palette)]


def build_custom(name: str, spec: dict, known: dict[str, Palette]) -> Palette:
    """A user theme from fdtui.conf: ``base = "<theme>"`` plus any palette keys to override."""
    base_name = spec.get("base", DEFAULT_THEME)
    if base_name not in known:
        raise ValueError(f"theme '{name}': unknown base theme '{base_name}'")
    unknown = set(spec) - set(PALETTE_KEYS) - {"base"}
    if unknown:
        raise ValueError(f"theme '{name}': unknown keys {', '.join(sorted(unknown))}")
    return replace(known[base_name], **{k: v for k, v in spec.items() if k != "base"})


def css_variables(p: Palette) -> dict[str, str]:
    return {f"fd-{k.replace('_', '-')}": v for k, v in vars(p).items() if isinstance(v, str)}


def textual_theme(name: str, p: Palette) -> Theme:
    return Theme(
        name=f"fdtui-{name}",
        primary=p.cursor_bg, secondary=p.bar_bg, accent=p.header, warning=p.warn, error=p.error,
        success=p.ok, foreground=p.panel_fg, background=p.panel_bg, surface=p.panel_bg, panel=p.dialog_bg,
        dark=p.dark, variables=css_variables(p),
    )
