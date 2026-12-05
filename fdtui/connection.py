"""A connection to one server: an lftp session for browsing plus, for fdt://, a remote FDT server."""

from __future__ import annotations

from .config import Config
from .fdt import LogFn, RemoteFdtServer
from .fs.lftp import LftpSession
from .urls import ConnInfo


class Connection:
    def __init__(self, info: ConnInfo, cfg: Config, log: LogFn):
        self.info = info
        self.cfg = cfg
        self.log = log
        self.fs = LftpSession(info, cfg.ssh_options, cfg.lftp)
        self.fdt_server = RemoteFdtServer(info, cfg, log) if info.is_fdt else None
        self.closed = False

    @property
    def label(self) -> str:
        return self.info.display(with_path=False)

    async def open(self) -> str:
        """Log in and return the starting remote directory."""
        return await self.fs.connect()

    async def close(self) -> None:
        self.closed = True
        if self.fdt_server:
            await self.fdt_server.stop()
        await self.fs.close()
