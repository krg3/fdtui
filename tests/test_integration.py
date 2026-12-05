"""End-to-end tests against a real ssh host running FDT.

Skipped unless FDTUI_IT_HOST is set, e.g.:

    FDTUI_IT_HOST=localhost FDTUI_IT_JAR=~/fdt.jar FDTUI_IT_REMOTE_JAR=/home/me/fdt.jar \
        FDTUI_IT_SSH_OPTS="-o UserKnownHostsFile=/tmp/kh" pytest tests/test_integration.py

The host must accept your ssh key, and must see the same filesystem paths
under a scratch directory as this machine (so use localhost).
"""

from __future__ import annotations

import asyncio
import filecmp
import os
import shlex
import subprocess
import time

import pytest

from fdtui.config import Config, FdtConfig
from fdtui.connection import Connection
from fdtui.transfer import DOWN, UP, State, TransferQueue
from fdtui.urls import parse_url

HOST = os.environ.get("FDTUI_IT_HOST")
pytestmark = pytest.mark.skipif(not HOST, reason="set FDTUI_IT_HOST to run integration tests")


def make_cfg(port: int) -> Config:
    return Config(
        fdt=FdtConfig(jar=os.environ.get("FDTUI_IT_JAR", "~/fdt.jar"),
                      remote_jar=os.environ.get("FDTUI_IT_REMOTE_JAR", "fdt.jar"), port=port),
        ssh_options=shlex.split(os.environ.get("FDTUI_IT_SSH_OPTS", "")),
    )


def make_tree(root):
    (root / "tree" / "a" / "b").mkdir(parents=True)
    (root / "tree" / "empty").mkdir()
    (root / "tree" / "big.bin").write_bytes(os.urandom(3 * 1024 * 1024))
    (root / "tree" / "a" / "one.txt").write_text("one")
    (root / "tree" / "a" / "b" / "two:colon.txt").write_text("two")


def same_tree(a, b) -> bool:
    cmp = filecmp.dircmp(a, b)
    if cmp.left_only or cmp.right_only or cmp.diff_files or cmp.funny_files:
        return False
    return all(same_tree(os.path.join(a, d), os.path.join(b, d)) for d in cmp.common_dirs)


async def run_queue(q: TransferQueue, timeout: float = 300) -> None:
    assert q.start()
    try:
        async with asyncio.timeout(timeout):
            while q.running:
                await asyncio.sleep(0.2)
    except TimeoutError:
        await q.stop()
        raise AssertionError(f"queue timed out: {[(j.name, j.state, j.detail) for j in q.jobs]}") from None


@pytest.mark.parametrize("scheme,port", [("fdt", 54431), ("sftp", 0)])
async def test_round_trip(tmp_path, scheme, port):
    make_tree(tmp_path / "local")
    (tmp_path / "remote").mkdir()
    (tmp_path / "back").mkdir()
    msgs: list[tuple[str, str]] = []
    def log(level, message):
        msgs.append((level, message))
        print(time.strftime("%H:%M:%S"), level, message)

    conn = Connection(parse_url(f"{scheme}://{HOST}"), make_cfg(port), log)
    await conn.open()
    try:
        q = TransferQueue(lambda: None, log)
        q.add(UP, str(tmp_path / "local" / "tree"), str(tmp_path / "remote"), "tree", True, 0, conn, verify=True)
        q.add(DOWN, str(tmp_path / "remote" / "tree"), str(tmp_path / "back"), "tree", True, 0, conn, verify=True)
        await run_queue(q)
        assert [j.state for j in q.jobs] == [State.DONE, State.DONE], msgs
        assert [j.verified for j in q.jobs] == [True, True], msgs
        assert sorted(q.jobs[0].files) == ["tree/a/b/two:colon.txt", "tree/a/one.txt", "tree/big.bin"]
        assert same_tree(tmp_path / "local" / "tree", tmp_path / "back" / "tree")
        assert (tmp_path / "back" / "tree" / "empty").is_dir()
    finally:
        await conn.close()


async def test_fdt_failure_is_reported(tmp_path):
    conn = Connection(parse_url(f"fdt://{HOST}"), make_cfg(54432), lambda l, m: None)
    await conn.open()
    try:
        q = TransferQueue(lambda: None, lambda l, m: None)
        q.add(DOWN, str(tmp_path / "does-not-exist"), str(tmp_path), "does-not-exist", False, 1, conn)
        await run_queue(q)
        assert q.jobs[0].state == State.FAILED
        assert "exist" in q.jobs[0].error.lower()
    finally:
        await conn.close()


async def test_stop_and_resume(tmp_path):
    src = tmp_path / "big.bin"
    src.write_bytes(os.urandom(40 * 1024 * 1024))
    (tmp_path / "remote").mkdir()
    cfg = make_cfg(54433)
    cfg.fdt.extra_args = ["-limit", "4M"]  # ~10 s, so there is time to stop it
    conn = Connection(parse_url(f"fdt://{HOST}"), cfg, lambda l, m: None)
    await conn.open()
    try:
        q = TransferQueue(lambda: None, lambda l, m: None)
        job = q.add(UP, str(src), str(tmp_path / "remote"), "big.bin", False, src.stat().st_size, conn)
        assert q.start()
        async with asyncio.timeout(60):
            while job.rate == 0:
                await asyncio.sleep(0.2)
        await q.stop()
        assert job.state == State.STOPPED
        await asyncio.sleep(1)
        clients = subprocess.run(["pgrep", "-f", f"fdt.jar -c {HOST} -p 54433"], capture_output=True, text=True)
        assert clients.stdout.strip() == "", "FDT client still running after stop"
        cfg.fdt.extra_args = []
        await run_queue(q)
        assert job.state == State.DONE, job.error
        assert filecmp.cmp(src, tmp_path / "remote" / "big.bin", shallow=False)
    finally:
        await conn.close()
    await asyncio.sleep(1)
    servers = subprocess.run(["pgrep", "-f", "fdt.jar -p 54433"], capture_output=True, text=True)
    assert servers.stdout.strip() == "", "remote FDT server still running after disconnect"


async def test_verify_detects_mismatch(tmp_path):
    from fdtui.verify import verify_files

    (tmp_path / "l" / "d").mkdir(parents=True)
    (tmp_path / "r" / "d").mkdir(parents=True)
    for name, data in [("same.txt", b"same"), ("odd name 'x'.txt", b"x")]:
        (tmp_path / "l" / "d" / name).write_bytes(data)
        (tmp_path / "r" / "d" / name).write_bytes(data)
    (tmp_path / "l" / "d" / "changed.bin").write_bytes(b"one")
    (tmp_path / "r" / "d" / "changed.bin").write_bytes(b"two")
    (tmp_path / "l" / "d" / "missing.txt").write_bytes(b"m")
    info = parse_url(f"sftp://{HOST}")
    rels = ["d/same.txt", "d/odd name 'x'.txt", "d/changed.bin", "d/missing.txt"]
    bad = await verify_files(info, make_cfg(0), str(tmp_path / "l"), str(tmp_path / "r"), rels)
    assert bad == ["d/changed.bin", "d/missing.txt"]


@pytest.mark.skipif(not os.environ.get("FDTUI_IT_NET"), reason="set FDTUI_IT_NET=1 to test downloading fdt.jar")
async def test_jar_download(tmp_path):
    from fdtui.jar import ensure_local_jar

    cfg = make_cfg(0)
    cfg.fdt.jar = str(tmp_path / "cfg" / "fdt.jar")
    msgs = []
    assert await ensure_local_jar(cfg, lambda l, m: msgs.append(m)), msgs
    assert (tmp_path / "cfg" / "fdt.jar").stat().st_size > 1_000_000
    assert not (tmp_path / "cfg" / "fdt.jar.part").exists()


async def test_install_remote_jar(tmp_path):
    from fdtui.remote_setup import find_remote_jar, upload_jar

    cfg = make_cfg(0)
    cfg.fdt.remote_jar = str(tmp_path / "rhome" / ".config" / "fdtui" / "fdt.jar")
    conn = Connection(parse_url(f"fdt://{HOST}"), cfg, lambda l, m: None)
    await conn.open()
    try:
        target, present = await find_remote_jar(conn)
        assert not present and target == cfg.fdt.remote_jar
        seen: list[tuple[int, int]] = []
        await upload_jar(conn, target, lambda sent, total: seen.append((sent, total)))
        assert filecmp.cmp(cfg.fdt.jar_path, target, shallow=False)
        assert seen[-1][0] == seen[-1][1] == cfg.fdt.jar_path.stat().st_size
        assert (await find_remote_jar(conn))[1]
    finally:
        await conn.close()


@pytest.mark.parametrize("scheme,port", [("fdt", 54434), ("sftp", 0)])
async def test_move_removes_source_only_after_verified_copy(tmp_path, scheme, port):
    from fdtui.transfer import MOVE

    make_tree(tmp_path / "local")
    (tmp_path / "remote").mkdir()
    (tmp_path / "back").mkdir()
    def log(level, message):
        print(time.strftime("%H:%M:%S"), level, message)

    conn = Connection(parse_url(f"{scheme}://{HOST}"), make_cfg(port), log)
    await conn.open()
    try:
        q = TransferQueue(lambda: None, log)
        up = q.add(UP, str(tmp_path / "local" / "tree"), str(tmp_path / "remote"), "tree", True, 0, conn,
                   verify=True, action=MOVE)
        await run_queue(q)
        assert up.state == State.DONE and up.verified, up.error
        assert not (tmp_path / "local" / "tree").exists()
        assert (tmp_path / "remote" / "tree" / "a" / "b" / "two:colon.txt").read_text() == "two"
        down = q.add(DOWN, str(tmp_path / "remote" / "tree"), str(tmp_path / "back"), "tree", True, 0, conn,
                     verify=True, action=MOVE)
        await run_queue(q)
        assert down.state == State.DONE and down.verified, down.error
        assert not (tmp_path / "remote" / "tree").exists()
        assert (tmp_path / "back" / "tree" / "big.bin").stat().st_size == 3 * 1024 * 1024
    finally:
        await conn.close()


async def test_sftp_upload_reports_progress(tmp_path):
    src = tmp_path / "big.bin"
    src.write_bytes(os.urandom(64 * 1024 * 1024))
    (tmp_path / "remote").mkdir()
    conn = Connection(parse_url(f"sftp://{HOST}"), make_cfg(0), lambda l, m: None)
    await conn.open()
    seen: list[float] = []
    try:
        q = TransferQueue(lambda: seen.append(q.jobs[0].cur_bytes) if q.jobs else None, lambda l, m: None)
        job = q.add(UP, str(src), str(tmp_path / "remote"), "big.bin", False, src.stat().st_size, conn)
        # Throttle so the upload takes a few seconds.
        conn.fs.open_commands_orig = conn.fs.open_commands
        conn.fs.open_commands = lambda: conn.fs.open_commands_orig() + ["set net:limit-rate 16M"]
        await run_queue(q)
        assert job.state == State.DONE, job.error
        assert any(0 < b < job.size for b in seen), "no intermediate progress seen"
    finally:
        await conn.close()


@pytest.mark.parametrize("scheme,port", [("fdt", 54436), ("sftp", 0)])
async def test_priority_5_pauses_running_job(tmp_path, scheme, port):
    """Setting priority 5 pauses the running copy, runs the urgent one, then resumes."""
    big = tmp_path / "big.bin"
    big.write_bytes(os.urandom(48 * 1024 * 1024))
    small = tmp_path / "urgent.txt"
    small.write_text("urgent")
    (tmp_path / "remote").mkdir()
    cfg = make_cfg(port)
    if scheme == "fdt":
        cfg.fdt.extra_args = ["-limit", "4M"]
    msgs = []

    def log(level, message):
        msgs.append(message)
        print(time.strftime("%H:%M:%S"), level, message)

    conn = Connection(parse_url(f"{scheme}://{HOST}"), cfg, log)
    if scheme == "sftp":
        conn.fs.open_commands_orig = conn.fs.open_commands
        conn.fs.open_commands = lambda: conn.fs.open_commands_orig() + ["set net:limit-rate 8M"]
    await conn.open()
    try:
        q = TransferQueue(lambda: None, log)
        slow = q.add(UP, str(big), str(tmp_path / "remote"), "big.bin", False, big.stat().st_size, conn)
        urgent = q.add(UP, str(small), str(tmp_path / "remote"), "urgent.txt", False, 6, conn)
        assert q.start()
        async with asyncio.timeout(60):
            while slow.transferred == 0:
                await asyncio.sleep(0.2)
        note = q.set_priority(urgent, 5)
        assert "pausing" in note, note
        async with asyncio.timeout(120):
            while urgent.state != State.DONE:
                assert urgent.state != State.FAILED, urgent.error
                await asyncio.sleep(0.2)
        assert slow.state in (State.QUEUED, State.RUNNING) and slow.resume
        if scheme == "fdt":
            cfg.fdt.extra_args = []
        await run_queue(q) if not q.running else None
        async with asyncio.timeout(300):
            while q.running:
                await asyncio.sleep(0.2)
        assert slow.state == State.DONE, slow.error
        assert (tmp_path / "remote" / "urgent.txt").read_text() == "urgent"
        assert filecmp.cmp(big, tmp_path / "remote" / "big.bin", shallow=False)
    finally:
        await conn.close()
