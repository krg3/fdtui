"""Checking for Java (FDT needs 8 or newer) on this computer or a server, and how to install it.

A small POSIX sh probe reports the Java version, the operating system (/etc/os-release or
uname), the package managers present and, where it is cheap to ask, which OpenJDK packages
the system offers. ``plan_install`` turns that into a package name and an install command.
"""

from __future__ import annotations

import asyncio
import os
import re
import shlex
from dataclasses import dataclass, field

from .config import Config
from .fdt import ssh_base_args
from .urls import ConnInfo

MIN_JAVA = 8  # fdt.jar 0.27 is built for Java 8 (class file version 52)

PROBE_SCRIPT = r"""
J=$1
if command -v "$J" >/dev/null 2>&1; then
  echo "FDTUI_JAVA_PATH $(command -v "$J")"
  "$J" -version 2>&1 | head -n 3 | sed 's/^/FDTUI_JAVA /'
fi
echo "FDTUI_UNAME $(uname -s) $(uname -m)"
if [ -r /etc/os-release ]; then
  grep -E '^(ID|ID_LIKE|VERSION_ID|PRETTY_NAME)=' /etc/os-release | sed 's/^/FDTUI_OS_/'
fi
if [ "$(uname -s)" = Darwin ]; then echo "FDTUI_OS_PRETTY_NAME=macOS $(sw_vers -productVersion 2>/dev/null)"; fi
for pm in apt-get dnf yum pacman zypper apk pkg brew emerge xbps-install; do
  command -v $pm >/dev/null 2>&1 && echo "FDTUI_PM $pm"
done
echo "FDTUI_UID $(id -u)"
for s in sudo doas; do command -v $s >/dev/null 2>&1 && echo "FDTUI_ROOTCMD $s"; done
if command -v apt-cache >/dev/null 2>&1; then
  apt-cache pkgnames openjdk- 2>/dev/null | grep -E '^openjdk-[0-9]+-jre-headless$' | sed 's/^/FDTUI_AVAIL /'
elif command -v dnf >/dev/null 2>&1; then
  dnf -q -C list --available 'java-*-openjdk-headless' 2>/dev/null | awk '{print "FDTUI_AVAIL " $1}'
elif command -v apk >/dev/null 2>&1; then
  apk search -q 'openjdk*-jre-headless' 2>/dev/null | sed 's/^/FDTUI_AVAIL /'
fi
echo FDTUI_DONE
"""


def parse_java_major(text: str) -> int | None:
    """Major version from `java -version` output: '1.8.0_221' -> 8, '21.0.2' -> 21, '28-ea' -> 28."""
    m = re.search(r'version "(\d+)(?:\.(\d+))?', text) or re.search(r"\b(?:openjdk|java) (\d+)(?:\.(\d+))?", text)
    if not m:
        return None
    major = int(m.group(1))
    if major == 1 and m.group(2):
        major = int(m.group(2))
    return major


@dataclass
class JavaProbe:
    java_path: str | None = None
    version_text: str = ""
    major: int | None = None
    system: str = ""  # uname -s: Linux, Darwin, FreeBSD, ...
    arch: str = ""
    os_id: str = ""
    os_like: list[str] = field(default_factory=list)
    os_version: str = ""
    os_name: str = ""
    managers: list[str] = field(default_factory=list)
    uid: int | None = None
    root_cmds: list[str] = field(default_factory=list)
    available: list[str] = field(default_factory=list)  # installable OpenJDK package names

    @property
    def ok(self) -> bool:
        return self.major is not None and self.major >= MIN_JAVA

    @property
    def problem(self) -> str:
        """Why Java isn't usable, e.g. 'no Java' or 'Java 7, too old'."""
        if self.ok:
            return ""
        if self.java_path and self.major is None:
            return f"'{self.java_path}' doesn't run ({self.version_text.splitlines()[0] if self.version_text else 'no output'})"
        if self.java_path:
            return f"Java {self.major} is too old"
        return "no Java"

    @property
    def platform(self) -> str:
        name = self.os_name or self.system or "unknown system"
        return f"{name} ({self.arch})" if self.arch else name

    def family(self, *ids: str) -> bool:
        return self.os_id in ids or any(i in self.os_like for i in ids)


def _unquote(v: str) -> str:
    v = v.strip()
    return v[1:-1] if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'" else v


def parse_probe(out: str) -> JavaProbe:
    p = JavaProbe()
    java_lines = []
    for line in out.splitlines():
        if line.startswith("FDTUI_OS_"):
            key, _, val = line[len("FDTUI_OS_"):].partition("=")
            val = _unquote(val)
            if key == "ID":
                p.os_id = val.lower()
            elif key == "ID_LIKE":
                p.os_like = val.lower().split()
            elif key == "VERSION_ID":
                p.os_version = val
            elif key == "PRETTY_NAME":
                p.os_name = val
            continue
        key, _, rest = line.partition(" ")
        if key == "FDTUI_JAVA_PATH":
            p.java_path = rest.strip()
        elif key == "FDTUI_JAVA":
            java_lines.append(rest)
        elif key == "FDTUI_UNAME":
            p.system, _, p.arch = rest.partition(" ")
        elif key == "FDTUI_PM":
            p.managers.append(rest.strip())
        elif key == "FDTUI_UID" and rest.strip().isdigit():
            p.uid = int(rest.strip())
        elif key == "FDTUI_ROOTCMD":
            p.root_cmds.append(rest.strip())
        elif key == "FDTUI_AVAIL" and rest.strip():
            p.available.append(rest.strip().split(".")[0] if rest.startswith("java-") else rest.strip())
    p.version_text = "\n".join(java_lines)
    if p.java_path:
        p.major = parse_java_major(p.version_text)
    return p


@dataclass
class InstallPlan:
    package: str  # what will be installed, for the dialog
    command: str  # shell command line, "" if fdtui can't install it
    note: str = ""  # extra advice


def _newest(names: list[str], pattern: str) -> str | None:
    """The name matching ``pattern`` (one group: the Java version) with the highest version >= MIN_JAVA."""
    best: tuple[int, str] | None = None
    for n in names:
        m = re.fullmatch(pattern, n)
        if m and int(m.group(1)) >= MIN_JAVA and (best is None or int(m.group(1)) > best[0]):
            best = (int(m.group(1)), n)
    return best[1] if best else None


def _as_root(p: JavaProbe, *cmds: str) -> str:
    if p.uid == 0:
        return " && ".join(cmds)
    for r in ("sudo", "doas"):
        if r in p.root_cmds:
            return " && ".join(f"{r} {c}" for c in cmds)
    return "su root -c " + shlex.quote(" && ".join(cmds))


def plan_install(p: JavaProbe) -> InstallPlan:
    """Which package provides a headless Java runtime on this system, and the command to install it."""
    pm = set(p.managers)
    if p.system == "Darwin":
        if "brew" in pm:
            return InstallPlan("Eclipse Temurin JDK (Homebrew cask temurin)", "brew install --cask temurin",
                               "Homebrew may ask for your password to run the installer.")
        return InstallPlan("a Java runtime", "", "Install Homebrew (https://brew.sh) and run "
                           "'brew install --cask temurin', or get a JDK from https://adoptium.net")
    if "apt-get" in pm:
        pkg = _newest(p.available, r"openjdk-(\d+)-jre-headless") or "default-jre-headless"
        return InstallPlan(pkg, _as_root(p, "apt-get update", f"apt-get install -y {pkg}"))
    if "dnf" in pm or "yum" in pm:
        tool = "dnf" if "dnf" in pm else "yum"
        pkg = _newest(p.available, r"java-(\d+)-openjdk-headless")
        if not pkg:
            if p.os_id == "amzn":
                pkg = "java-21-amazon-corretto-headless"
            elif p.os_id == "fedora":
                pkg = "java-latest-openjdk-headless"
            else:  # RHEL, Rocky, Alma, CentOS Stream, Oracle Linux 8-10
                pkg = "java-21-openjdk-headless"
        return InstallPlan(pkg, _as_root(p, f"{tool} install -y {pkg}"))
    if "pacman" in pm:
        return InstallPlan("jre-openjdk-headless", _as_root(p, "pacman -S --needed --noconfirm jre-openjdk-headless"))
    if "zypper" in pm:
        return InstallPlan("java-21-openjdk-headless",
                           _as_root(p, "zypper --non-interactive install java-21-openjdk-headless"))
    if "apk" in pm:
        pkg = _newest(p.available, r"openjdk(\d+)-jre-headless") or "openjdk21-jre-headless"
        return InstallPlan(pkg, _as_root(p, f"apk add {pkg}"))
    if p.system == "FreeBSD" and "pkg" in pm:
        return InstallPlan("openjdk21", _as_root(p, "pkg install -y openjdk21"),
                           "OpenJDK on FreeBSD wants fdescfs on /dev/fd and procfs on /proc (see 'pkg info -D openjdk21').")
    if "xbps-install" in pm:
        return InstallPlan("openjdk21-jre", _as_root(p, "xbps-install -Sy openjdk21-jre"))
    if "emerge" in pm:
        return InstallPlan("dev-java/openjdk-jre-bin", _as_root(p, "emerge --noreplace dev-java/openjdk-jre-bin"))
    return InstallPlan("a Java runtime (8 or newer)", "",
                       f"fdtui doesn't know how to install packages on {p.platform}; install Java by hand.")


# -- running the probe and the installer ---------------------------------------


def _probe_argv(java: str) -> list[str]:
    return ["sh", "-c", PROBE_SCRIPT, "fdtui-probe", java]


async def _communicate(argv: list[str], env: dict[str, str] | None = None, timeout: float = 60) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        start_new_session=True, env={**os.environ, **(env or {})})
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        raise
    return proc.returncode or 0, out.decode(errors="replace")


async def probe_local(java: str) -> JavaProbe:
    _, out = await _communicate(_probe_argv(java))
    return parse_probe(out)


async def probe_remote(info: ConnInfo, cfg: Config) -> JavaProbe | None:
    """None if the server can't be reached over ssh."""
    try:
        args, env = ssh_base_args(info, cfg)
        code, out = await _communicate([*args, shlex.join(_probe_argv(cfg.fdt.remote_java))], env)
    except (OSError, asyncio.TimeoutError, Exception):  # noqa: BLE001 - FdtError (no sshpass) too
        return None
    if code == 255 or "FDTUI_DONE" not in out:
        return None
    return parse_probe(out)


def interactive_install_argv(command: str, remote: ConnInfo | None, cfg: Config) -> tuple[list[str], dict[str, str]]:
    """argv (and extra environment) to run the install command with the terminal attached,
    so sudo can ask for a password. Remote installs run over ssh -t."""
    if remote is None:
        return ["sh", "-c", command], {}
    args, env = ssh_base_args(remote, cfg)
    args = ["-t" if a == "-T" else a for a in args]
    if args[:2] == ["sshpass", "-e"]:
        # sshpass treats any later "password:" prompt as a failed login; only match ssh's own prompt.
        args[2:2] = ["-P", "'s password:"]
    return [*args, f"sh -c {shlex.quote(command)}"], env
