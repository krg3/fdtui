"""Checking transferred files with sha256 on both sides.

The local side is hashed with Python's hashlib. The remote side runs
sha256sum (or ``shasum -a 256``) over ssh, so it works for sftp://, fish://
and fdt:// connections.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shlex

from .config import Config
from .fdt import ssh_base_args
from .urls import ConnInfo

_LINE_RE = re.compile(r"^(\\?)([0-9a-fA-F]{64}) [ *](.*)$")


class VerifyUnavailable(Exception):
    """Verification can't be done for this connection (no ssh, no sha256 tool)."""


class VerifyError(Exception):
    pass


def can_verify(info: ConnInfo) -> bool:
    return info.uses_ssh


def remote_script(parent: str) -> str:
    return (
        f"cd -- {shlex.quote(parent)} || exit 5; "
        'if command -v sha256sum >/dev/null 2>&1; then H="sha256sum"; '
        'elif command -v shasum >/dev/null 2>&1; then H="shasum -a 256"; '
        "else echo FDTUI_NOSHA; exit 4; fi; "
        "tr '\\n' '\\0' | xargs -0 $H --"
    )


def parse_sums(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        m = _LINE_RE.match(line)
        if not m:
            continue
        escaped, digest, name = m.groups()
        if escaped:  # sha256sum escapes '\\' and newlines in names
            name = name.replace("\\n", "\n").replace("\\\\", "\\")
        out[name] = digest.lower()
    return out


def _hash_local(parent: str, rels: list[str]) -> dict[str, str]:
    out = {}
    for rel in rels:
        try:
            with open(os.path.join(parent, rel), "rb") as f:
                out[rel] = hashlib.file_digest(f, "sha256").hexdigest()
        except OSError:
            pass
    return out


# ssh errors worth another try: sshd drops new connections for a moment when many arrive at
# once (MaxStartups) or penalises a busy client (PerSourcePenalties, 15 s at least).
TRANSIENT_SSH = ("connection reset", "connection closed", "kex_exchange_identification", "broken pipe")
SSH_ATTEMPTS = 5  # waits 2, 4, 8, 10 s between them


async def _hash_remote(info: ConnInfo, cfg: Config, parent: str, rels: list[str]) -> dict[str, str]:
    for attempt in range(1, SSH_ATTEMPTS + 1):
        try:
            return await _hash_remote_once(info, cfg, parent, rels)
        except VerifyUnavailable as e:
            if attempt == SSH_ATTEMPTS or not any(t in str(e).lower() for t in TRANSIENT_SSH):
                raise
            await asyncio.sleep(min(2 ** attempt, 10))
    raise AssertionError("unreachable")


async def _hash_remote_once(info: ConnInfo, cfg: Config, parent: str, rels: list[str]) -> dict[str, str]:
    if not can_verify(info):
        raise VerifyUnavailable(f"{info.scheme}:// has no shell access to run sha256sum")
    try:
        args, env = ssh_base_args(info, cfg)
    except Exception as e:  # noqa: BLE001 - e.g. password login without sshpass
        raise VerifyUnavailable(str(e)) from None
    proc = await asyncio.create_subprocess_exec(
        *args, "sh -c " + shlex.quote(remote_script(parent)),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        start_new_session=True, env={**os.environ, **env},
    )
    try:
        out, err = await proc.communicate(("\n".join(rels) + "\n").encode())
    except asyncio.CancelledError:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        raise
    text = out.decode(errors="replace")
    if proc.returncode == 4 or "FDTUI_NOSHA" in text:
        raise VerifyUnavailable("neither sha256sum nor shasum is installed on the server")
    if proc.returncode == 255:
        raise VerifyUnavailable("ssh failed: " + (err.decode(errors="replace").strip().splitlines() or ["?"])[-1])
    if proc.returncode == 5:
        raise VerifyError(f"remote directory {parent} not found")
    return parse_sums(text)


async def verify_files(info: ConnInfo, cfg: Config, local_parent: str, remote_parent: str,
                       rels: list[str]) -> list[str]:
    """Hash ``rels`` (relative paths) under both parents. Returns the files that differ or are missing."""
    if not rels:
        return []
    local, remote = await asyncio.gather(
        asyncio.to_thread(_hash_local, local_parent, rels),
        _hash_remote(info, cfg, remote_parent, rels),
    )
    return [r for r in rels if r not in local or r not in remote or local[r] != remote[r]]
