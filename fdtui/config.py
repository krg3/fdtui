"""User configuration, read from ~/.config/fdtui/fdtui.conf (TOML)."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .themes import DEFAULT_THEME, THEMES, Palette, build_custom

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "fdtui"
CONFIG_FILE = CONFIG_DIR / "fdtui.conf"
HISTORY_LOG = CONFIG_DIR / "history.log"
BOOKMARKS_FILE = CONFIG_DIR / "bookmarks"
DEFAULT_JAR = CONFIG_DIR / "fdt.jar"
# Installed by the Debian package; used when DEFAULT_JAR doesn't exist.
SYSTEM_JAR = Path("/usr/share/fdtui/fdt.jar")
DEFAULT_EDITORS = ("nano", "vim", "vi")
FDT_JAR_URL = "https://github.com/fast-data-transfer/fdt/releases/download/0.27.0/fdt.jar"

EXAMPLE_CONFIG = f"""\
# fdtui configuration (TOML)

[ui]
# dark-blue (default), burnt-orange, solarized, dracula, or a [themes.<name>] below.
# S (Settings) in fdtui changes this.
theme = "{DEFAULT_THEME}"
show_hidden = false
# Editor for F2, e.g. "nano", "vim" or "emacs -nw". Empty: nano, else vim, else vi.
editor = ""

[history]
# Keep a log of finished transfers in history.log (shown in the Activity pane, A).
enabled = true

[servers]
# Remember servers you connect to, for autocomplete in the Connect dialog (F9).
# Passwords are never stored.
remember = true
recent = []

[transfer]
# Check every file with sha256 after it is copied. Needs ssh access to the
# server (sftp://, fish:// or fdt://) and sha256sum (or shasum) on it.
# Can also be switched per copy in the F5 dialog.
verify = false
# Connections per file for sftp:// downloads (lftp pget -n), 1-16. Change it
# while connected with F11 (fewer) and F12 (more).
sftp_threads = 2

[fdt]
# Local Java and FDT jar used for the FDT client. If the jar is missing,
# fdtui uses {SYSTEM_JAR} (from the Debian package), or else downloads it from:
#   {FDT_JAR_URL}
java = "java"
jar = "{DEFAULT_JAR}"
# Java and FDT jar on the remote host. A relative path is relative to the
# remote login directory. fdtui starts the remote FDT server over ssh.
remote_java = "java"
remote_jar = ".config/fdtui/fdt.jar"
# TCP port the remote FDT server listens on.
port = 54321
# Parallel TCP streams per transfer (FDT -P).
streams = 4
# Only let the connecting client's IP reach the remote server (FDT -f).
# IPv4 only; skipped automatically when the ssh client address is IPv6.
restrict_to_client = true
# Extra arguments added to every FDT client command, e.g. ["-limit", "100M"].
extra_args = []

[ssh]
# Extra options for ssh, used by lftp (sftp), FDT server start-up and verification.
options = []

# A custom theme: start from a built-in one and override colors.
# [themes.my-theme]
# base = "dracula"
# cursor_bg = "#ff79c6"
# Keys: {", ".join(f.name for f in Palette.__dataclass_fields__.values() if f.name != "dark")}
"""


@dataclass
class FdtConfig:
    java: str = "java"
    jar: str = str(DEFAULT_JAR)
    remote_java: str = "java"
    remote_jar: str = ".config/fdtui/fdt.jar"
    port: int = 54321
    streams: int = 4
    restrict_to_client: bool = True
    extra_args: list[str] = field(default_factory=list)

    @property
    def jar_path(self) -> Path:
        """The configured jar; for the default location, the packaged one if that is all there is."""
        path = Path(self.jar).expanduser()
        if path == DEFAULT_JAR and not path.is_file() and SYSTEM_JAR.is_file():
            return SYSTEM_JAR
        return path


@dataclass
class Config:
    fdt: FdtConfig = field(default_factory=FdtConfig)
    ssh_options: list[str] = field(default_factory=list)
    show_hidden: bool = False
    theme: str = DEFAULT_THEME
    editor: str = ""  # F2 editor command; empty = first of DEFAULT_EDITORS found
    verify: bool = False
    sftp_threads: int = 2  # lftp pget -n for sftp:// downloads, 1-16
    history: bool = True
    remember_servers: bool = True
    servers: list[str] = field(default_factory=list)
    themes: dict[str, Palette] = field(default_factory=lambda: dict(THEMES))
    lftp: str = "lftp"
    path: Path | None = None  # the file this was loaded from, for saving settings

    def check_lftp(self) -> str | None:
        return None if shutil.which(self.lftp) else f"'{self.lftp}' was not found on PATH"

    def editor_command(self) -> list[str] | None:
        """The F2 editor as argv: the configured one, else nano, vim or vi, whichever is installed first."""
        if self.editor:
            try:
                return shlex.split(self.editor) or None
            except ValueError:
                return None
        for name in DEFAULT_EDITORS:
            if shutil.which(name):
                return [name]
        return None

    def check_fdt(self) -> str | None:
        if not shutil.which(self.fdt.java):
            return (f"Java ('{self.fdt.java}') was not found on PATH; fdtui offers to install it "
                    "when you connect with fdt://")
        if not self.fdt.jar_path.is_file():
            return f"FDT jar not found at {self.fdt.jar_path}"
        return None


def _pick(section: dict, key: str, default, kind):
    value = section.get(key, default)
    if not isinstance(value, kind):
        raise ValueError(f"config: '{key}' should be {kind.__name__}, got {value!r}")
    return value


def _threads(n: int) -> int:
    if not 1 <= n <= 16:
        raise ValueError(f"config: 'sftp_threads' should be 1 to 16, got {n}")
    return n


def load_config(path: Path | None = None) -> Config:
    path = path or CONFIG_FILE
    data: dict = {}
    if path.is_file():
        with path.open("rb") as f:
            data = tomllib.load(f)
    fdt = data.get("fdt", {})
    ui = data.get("ui", {})
    d = FdtConfig()
    themes = dict(THEMES)
    for name, spec in data.get("themes", {}).items():
        if not isinstance(spec, dict):
            raise ValueError(f"config: [themes.{name}] should be a table")
        themes[name] = build_custom(name, spec, themes)
    theme = _pick(ui, "theme", DEFAULT_THEME, str)
    if theme not in themes:
        raise ValueError(f"config: unknown theme '{theme}' (choose from {', '.join(themes)})")
    return Config(
        fdt=FdtConfig(
            java=_pick(fdt, "java", d.java, str),
            jar=_pick(fdt, "jar", d.jar, str),
            remote_java=_pick(fdt, "remote_java", d.remote_java, str),
            remote_jar=_pick(fdt, "remote_jar", d.remote_jar, str),
            port=_pick(fdt, "port", d.port, int),
            streams=_pick(fdt, "streams", d.streams, int),
            restrict_to_client=_pick(fdt, "restrict_to_client", d.restrict_to_client, bool),
            extra_args=[str(a) for a in _pick(fdt, "extra_args", [], list)],
        ),
        ssh_options=[str(a) for a in _pick(data.get("ssh", {}), "options", [], list)],
        show_hidden=_pick(ui, "show_hidden", False, bool),
        theme=theme,
        editor=_pick(ui, "editor", "", str).strip(),
        verify=_pick(data.get("transfer", {}), "verify", False, bool),
        sftp_threads=_threads(_pick(data.get("transfer", {}), "sftp_threads", 2, int)),
        history=_pick(data.get("history", {}), "enabled", True, bool),
        remember_servers=_pick(data.get("servers", {}), "remember", True, bool),
        servers=[str(u) for u in _pick(data.get("servers", {}), "recent", [], list)],
        themes=themes,
        path=path,
    )


def write_example_config() -> Path | None:
    """Create a commented config file on first run. Returns the path if created."""
    if CONFIG_FILE.exists():
        return None
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(EXAMPLE_CONFIG)
    return CONFIG_FILE


def _toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value)  # JSON string escapes are valid TOML basic strings
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    raise TypeError(f"can't write {value!r} to the config file")


def set_conf_value(section: str, key: str, value, path: Path | None = None) -> None:
    """Set ``key = value`` in ``[section]``, keeping comments and everything else as is."""
    path = path or CONFIG_FILE
    text = path.read_text() if path.exists() else ""
    line = f"{key} = {_toml_value(value)}"
    head = re.search(rf"(?m)^\[{re.escape(section)}\][ \t]*$", text)
    if head:
        nxt = re.search(r"(?m)^\[", text[head.end():])
        end = head.end() + nxt.start() if nxt else len(text)
        body = text[head.end():end]
        new, n = re.subn(rf"(?m)^{re.escape(key)}[ \t]*=.*$", lambda _m: line, body, count=1)
        if not n:
            new = "\n" + line + body
        text = text[:head.end()] + new + text[end:]
    else:
        text = text.rstrip("\n") + ("\n\n" if text.strip() else "") + f"[{section}]\n{line}\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def save_theme(name: str, path: Path | None = None) -> None:
    set_conf_value("ui", "theme", name, path)


# -- recently used servers (autocomplete) ----------------------------------------


def remember_server(cfg: Config, url: str, keep: int = 30) -> None:
    """Put ``url`` (no password) first in [servers] recent, if remembering is on."""
    if not cfg.remember_servers:
        return
    cfg.servers = [url] + [u for u in cfg.servers if u != url][: keep - 1]
    try:
        set_conf_value("servers", "recent", cfg.servers, cfg.path)
    except OSError:
        pass


# -- bookmarks ----------------------------------------------------------------
# One per line: "<name><TAB><location>". A location is a local absolute path,
# or a URL without password such as fdt://me@host/data/in.


@dataclass
class Bookmark:
    name: str
    location: str

    @property
    def is_remote(self) -> bool:
        return "://" in self.location


def load_bookmarks(path: Path | None = None) -> list[Bookmark]:
    path = path or BOOKMARKS_FILE
    out = []
    try:
        for line in path.read_text().splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            name, sep, loc = line.partition("\t")
            out.append(Bookmark(name.strip(), loc.strip()) if sep else Bookmark(line.strip(), line.strip()))
    except OSError:
        pass
    return out


def save_bookmarks(items: list[Bookmark], path: Path | None = None) -> None:
    path = path or BOOKMARKS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# fdtui bookmarks: <name><TAB><local path or URL>"]
    lines += [f"{b.name.replace(chr(9), ' ')}\t{b.location}" for b in items]
    path.write_text("\n".join(lines) + "\n")
