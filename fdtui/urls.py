"""Parsing of connection URLs typed into the Connect dialog."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

# Schemes lftp can browse. "fdt" is ours: browse over sftp, transfer with FDT.
LFTP_SCHEMES = {"sftp", "ftp", "ftps", "fish", "http", "https", "hftp"}
SCHEMES = LFTP_SCHEMES | {"fdt"}


class URLError(ValueError):
    pass


@dataclass
class ConnInfo:
    scheme: str
    host: str
    user: str | None = None
    port: int | None = None
    path: str | None = None
    password: str | None = None

    @property
    def is_fdt(self) -> bool:
        return self.scheme == "fdt"

    @property
    def browse_scheme(self) -> str:
        """The scheme lftp uses for browsing."""
        return "sftp" if self.is_fdt else self.scheme

    @property
    def uses_ssh(self) -> bool:
        return self.browse_scheme in ("sftp", "fish")

    def display(self, with_path: bool = True) -> str:
        """URL without the password, for titles, logs and history."""
        user = f"{self.user}@" if self.user else ""
        port = f":{self.port}" if self.port else ""
        host = f"[{self.host}]" if ":" in self.host else self.host
        path = (self.path or "") if with_path else ""
        return f"{self.scheme}://{user}{host}{port}{path}"


def parse_url(text: str, password: str | None = None) -> ConnInfo:
    """Parse e.g. ``fdt://user@host:2222/data``. A bare ``user@host`` means sftp."""
    text = text.strip()
    if not text:
        raise URLError("Enter a URL such as sftp://user@host or fdt://user@host")
    if "://" not in text:
        text = "sftp://" + text
    parts = urlsplit(text)
    scheme = parts.scheme.lower()
    if scheme not in SCHEMES:
        raise URLError(f"Unsupported scheme '{scheme}'. Use one of: {', '.join(sorted(SCHEMES))}")
    if not parts.hostname:
        raise URLError("The URL has no host name")
    try:
        port = parts.port
    except ValueError as e:
        raise URLError(f"Bad port: {e}") from None
    user = unquote(parts.username) if parts.username else None
    url_pw = unquote(parts.password) if parts.password is not None else None
    path = unquote(parts.path) if parts.path not in ("", "/") else (parts.path or None)
    return ConnInfo(
        scheme=scheme,
        host=parts.hostname,
        user=user,
        port=port,
        path=path,
        password=password if password else url_pw,
    )
