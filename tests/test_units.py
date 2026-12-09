from fdtui.config import Config, FdtConfig
from fdtui.fdt import Batch, client_command, parse_progress, plan_batches, remote_server_script
from fdtui.fs import WalkItem
from fdtui.fs.lftp import lq, parse_cls_line, parse_find_line
from fdtui.urls import URLError, parse_url

import pytest


def test_parse_url_fdt():
    c = parse_url("fdt://alice@example.org:2222/data/in")
    assert (c.scheme, c.user, c.host, c.port, c.path) == ("fdt", "alice", "example.org", 2222, "/data/in")
    assert c.is_fdt and c.browse_scheme == "sftp"
    assert c.display(with_path=False) == "fdt://alice@example.org:2222"


def test_parse_url_defaults_and_password():
    c = parse_url("bob@host", password="pw")
    assert (c.scheme, c.user, c.host, c.port, c.path, c.password) == ("sftp", "bob", "host", None, None, "pw")
    assert parse_url("ftp://u:se%40cret@h").password == "se@cret"
    assert "se@cret" not in parse_url("ftp://u:se%40cret@h").display()


@pytest.mark.parametrize("bad", ["", "gopher://h", "sftp://", "sftp://h:99999"])
def test_parse_url_errors(bad):
    with pytest.raises(URLError):
        parse_url(bad)


def test_lq_quoting():
    assert lq('a "b" \\c') == '"a \\"b\\" \\\\c"'


def test_parse_cls_lines():
    e = parse_cls_line("-rw-rw-r--    1 kyle     kyle     314572800 2026-12-05 13:55 big file.bin")
    assert (e.name, e.is_dir, e.size, e.mtime) == ("big file.bin", False, 314572800, "2026-12-05 13:55")
    d = parse_cls_line("drwxrwxr-x    2 kyle     kyle           60 2026-12-05 13:55 sub/")
    assert (d.name, d.is_dir) == ("sub", True)
    ld = parse_cls_line('lrwxrwxrwx    1 kyle     kyle           16 2026-12-05 14:03 dlnk@ -> we "x"/')
    assert (ld.name, ld.is_dir, ld.is_link, ld.link_target) == ("dlnk", True, True, 'we "x"')
    lf = parse_cls_line("lrwxrwxrwx    1 kyle     kyle           10 2026-12-05 14:03 lnk@ -> sp ace.txt")
    assert (lf.name, lf.is_dir, lf.is_link) == ("lnk", False, True)
    assert parse_cls_line("drwxrwxr-x    3 kyle     kyle           80 2026-12-05 13:55 ./") is None
    # numeric owner names must not confuse the size column
    n = parse_cls_line("-rw-r--r--    1 1001     1001          42 2026-01-02 03:04 x")
    assert (n.name, n.size) == ("x", 42)


def test_parse_find_lines():
    assert parse_find_line("-rw-rw-r--  kyle/kyle  3 2026-12-05 13:55:38 /r/src/sub/a b.txt") == \
        ("/r/src/sub/a b.txt", False, False, 3)
    assert parse_find_line("drwxrwxr-x  kyle/kyle  60 2026-12-05 13:55:38 /r/src/sub/") == ("/r/src/sub", True, False, 60)
    assert parse_find_line("lrwxrwxrwx  kyle/kyle  10 2026-12-05 14:03:59 /q/lnk -> t")[2] is True


def test_parse_progress():
    p = parse_progress("... reportStatus Net Out: 120.783 Mb/s\tAvg: 101.642 Mb/s 82.67% ( 04s )")
    assert p.rate_bps == pytest.approx(120.783e6 / 8)
    assert p.avg_bps == pytest.approx(101.642e6 / 8)
    assert p.percent == pytest.approx(82.67)
    q = parse_progress("Net In: 0.000 b/s\tAvg: 94.075 Mb/s")
    assert q.rate_bps == 0 and q.percent is None
    assert parse_progress("FDT started in client mode") is None


def test_plan_batches_keeps_structure():
    items = [WalkItem("tree", True, 0), WalkItem("tree/big", False, 10), WalkItem("tree/a", True, 0),
             WalkItem("tree/a/one", False, 1), WalkItem("tree/a/b", True, 0), WalkItem("tree/a/b/two", False, 2),
             WalkItem("tree/empty", True, 0)]
    batches, dirs = plan_batches(items, "/src", "/dst")
    got = {b.dest_dir: (b.sources, b.size) for b in batches}
    assert got == {"/dst/tree": (["/src/tree/big"], 10), "/dst/tree/a": (["/src/tree/a/one"], 1),
                   "/dst/tree/a/b": (["/src/tree/a/b/two"], 2)}
    assert "/dst/tree/empty" in dirs


def test_plan_single_file():
    batches, dirs = plan_batches([WalkItem("f.bin", False, 5)], "/src", "/dst")
    assert [(b.dest_dir, b.sources, b.key) for b in batches] == [("/dst", ["/src/f.bin"], ".")]
    assert dirs == []


def test_client_command_uses_file_list():
    cfg = Config(fdt=FdtConfig(jar="/x/fdt.jar", port=5555, streams=8, extra_args=["-limit", "10M"]))
    cmd = client_command(cfg, "h", Batch("/d", ["/s/a:b"], 1), pull=True, file_list="/tmp/fl")
    assert cmd[:3] == ["java", "-jar", "/x/fdt.jar"]
    assert "-pull" in cmd and cmd[-4:] == ["-d", "/d", "-fl", "/tmp/fl"]
    assert "/s/a:b" not in cmd  # never on argv: FDT would read it as host:path
    assert cmd[cmd.index("-P") + 1] == "8" and cmd[cmd.index("-p") + 1] == "5555"


def test_remote_script_stops_with_session():
    s = remote_server_script(Config(fdt=FdtConfig(remote_jar="my dir/fdt.jar")))
    assert "'my dir/fdt.jar'" in s and "cat >/dev/null; kill $pid" in s
    assert "-f $ip" in s and " -S" not in s


# -- themes, config, bookmarks, verification ---------------------------------------

from fdtui.config import Bookmark, load_bookmarks, load_config, save_bookmarks, save_theme  # noqa: E402
from fdtui.jar import download_commands  # noqa: E402
from fdtui.themes import THEMES, build_custom, css_variables, textual_theme  # noqa: E402
from fdtui.verify import parse_sums, remote_script  # noqa: E402


def test_builtin_themes_complete():
    assert set(THEMES) == {"dark-blue", "burnt-orange", "solarized", "dracula"}
    keys = set(css_variables(THEMES["dark-blue"]))
    for name, pal in THEMES.items():
        assert set(css_variables(pal)) == keys
        assert all(v.startswith("#") and len(v) == 7 for v in css_variables(pal).values()), name
        assert textual_theme(name, pal).name == f"fdtui-{name}"


def test_custom_theme_and_errors():
    t = build_custom("mine", {"base": "dracula", "cursor_bg": "#123456"}, THEMES)
    assert t.cursor_bg == "#123456" and t.panel_bg == THEMES["dracula"].panel_bg
    with pytest.raises(ValueError):
        build_custom("x", {"base": "nope"}, THEMES)
    with pytest.raises(ValueError):
        build_custom("x", {"colour": "#000000"}, THEMES)


def test_config_file_themes(tmp_path):
    conf = tmp_path / "fdtui.conf"
    conf.write_text('[ui]\ntheme = "mine"\n\n[themes.mine]\nbase = "solarized"\nheader = "#ff0000"\n'
                    '[transfer]\nverify = true\n')
    cfg = load_config(conf)
    assert cfg.theme == "mine" and cfg.themes["mine"].header == "#ff0000" and cfg.verify
    conf.write_text('[ui]\ntheme = "nope"\n')
    with pytest.raises(ValueError):
        load_config(conf)


def test_save_theme_keeps_rest_of_file(tmp_path):
    conf = tmp_path / "fdtui.conf"
    conf.write_text('# hello\n[ui]\ntheme = "dark-blue"\nshow_hidden = true\n\n[fdt]\nport = 1\n')
    save_theme("dracula", conf)
    text = conf.read_text()
    assert 'theme = "dracula"' in text and "# hello" in text and "show_hidden = true" in text
    assert load_config(conf).fdt.port == 1
    conf.write_text("[fdt]\nport = 2\n")
    save_theme("solarized", conf)
    assert load_config(conf).theme == "solarized" and load_config(conf).fdt.port == 2
    conf.write_text("[ui]\nshow_hidden = true\n")
    save_theme("dracula", conf)
    assert load_config(conf).theme == "dracula" and load_config(conf).show_hidden


def test_bookmarks_round_trip(tmp_path):
    f = tmp_path / "bookmarks"
    items = [Bookmark("home", "/home/me"), Bookmark("data on hpc", "fdt://me@hpc:2222/data/in")]
    save_bookmarks(items, f)
    got = load_bookmarks(f)
    assert got == items and not got[0].is_remote and got[1].is_remote


def test_parse_sums():
    a, b = "a" * 64, "B" * 64
    text = f"{a}  tree/x y.txt\n{b} *tree/bin\n\\{a}  tree/new\\nline\nsha256sum: tree/gone: No such file\n"
    assert parse_sums(text) == {"tree/x y.txt": a, "tree/bin": b.lower(), "tree/new\nline": a}


def test_remote_script_quotes_parent():
    s = remote_script("/data/it's here")
    assert "cd -- '/data/it'\"'\"'s here'" in s and "shasum -a 256" in s


def test_download_command_order(monkeypatch, tmp_path):
    import shutil
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}" if name in ("wget", "curl") else None)
    cmds = download_commands(Config(), "https://x/fdt.jar", tmp_path / "fdt.jar.part")
    assert [c[0] for c in cmds] == ["wget", "curl"]


# -- activity log, settings writer, queue priority, remote jar path ------------------

from datetime import datetime  # noqa: E402

from fdtui.activity import Activity, ActivityLog  # noqa: E402
from fdtui.config import remember_server, set_conf_value  # noqa: E402
from fdtui.remote_setup import remote_jar_path  # noqa: E402
from fdtui.transfer import State, TransferQueue  # noqa: E402


def _act(**kw):
    base = dict(start=datetime(2026, 12, 5, 10, 0, 0), end=datetime(2026, 12, 5, 10, 1, 40), direction="up",
                action="copy", method="fdt", server="fdt://me@h", source="/data/a\tb.bin", destination="/in",
                size=1000, verified="yes", result="ok")
    base.update(kw)
    return Activity(**base)


def test_activity_line_round_trip():
    a = _act(error="line1\nline2 \\ x")
    b = Activity.from_line(a.to_line())
    assert b == a and b.name == "a\tb.bin" and b.seconds == 100 and b.avg_rate == 10
    assert _act(result="failed").avg_rate == 0
    assert Activity.from_line("# header") is None and Activity.from_line("garbage") is None


def test_activity_log_persistence(tmp_path):
    f = tmp_path / "history.log"
    log = ActivityLog(f, enabled=True)
    log.add(_act())
    log.add(_act(source="/x"))
    assert f.read_text().startswith("# fdtui transfer history")
    assert [a.source for a in ActivityLog(f, enabled=True).items] == ["/data/a\tb.bin", "/x"]
    off = ActivityLog(tmp_path / "off.log", enabled=False)
    off.add(_act())
    assert len(off.items) == 1 and not (tmp_path / "off.log").exists()


def test_set_conf_value_types(tmp_path):
    conf = tmp_path / "fdtui.conf"
    conf.write_text("# keep me\n[servers]\nremember = true\nrecent = []\n\n[fdt]\nport = 1\n")
    set_conf_value("servers", "recent", ['fdt://a@b', 'sftp://"q"@c'], conf)
    set_conf_value("history", "enabled", False, conf)
    set_conf_value("fdt", "streams", 8, conf)
    cfg = load_config(conf)
    assert cfg.servers == ['fdt://a@b', 'sftp://"q"@c'] and cfg.history is False
    assert cfg.fdt.streams == 8 and cfg.fdt.port == 1 and "# keep me" in conf.read_text()


def test_remember_server(tmp_path):
    conf = tmp_path / "fdtui.conf"
    conf.write_text("")
    cfg = load_config(conf)
    for u in ["fdt://a@x", "sftp://b@y", "fdt://a@x"]:
        remember_server(cfg, u)
    assert load_config(conf).servers == ["fdt://a@x", "sftp://b@y"]
    cfg.remember_servers = False
    remember_server(cfg, "ftp://z")
    assert load_config(conf).servers == ["fdt://a@x", "sftp://b@y"]


async def test_queue_priority_order():
    q = TransferQueue(lambda: None, lambda l, m: None)
    jobs = [q.add("up", f"/s/{n}", "/d", n, False, 1, conn=None) for n in "abcd"]  # type: ignore[arg-type]
    assert [j.priority for j in jobs] == [3, 3, 3, 3]
    q.set_priority(jobs[2], 4)
    q.set_priority(jobs[3], 1)
    assert [j.name for j in q.jobs] == ["c", "a", "b", "d"]
    assert "queue started" in q.set_priority(jobs[1], 9)  # clamped to 5; the stopped queue starts
    assert jobs[1].priority == 5
    await q.stop()


class _FakeConn:
    closed = False

    class info:
        is_fdt = False
        scheme = "sftp"


async def test_queue_priority_5_preempts(monkeypatch):
    import asyncio
    import fdtui.transfer as t

    runs: list[tuple[str, bool]] = []
    gate: dict[str, asyncio.Event] = {}

    async def fake_job(job, notify, log):
        runs.append((job.name, job.resume))
        gate.setdefault(job.name, asyncio.Event())
        await gate[job.name].wait()

    monkeypatch.setattr(t, "run_lftp_job", fake_job)
    msgs: list[str] = []
    q = TransferQueue(lambda: None, lambda level, m: msgs.append(m))
    a, b, c = (q.add("up", f"/s/{n}", "/d", n, False, 1, conn=_FakeConn()) for n in "abc")  # type: ignore[arg-type]
    assert q.start()
    await asyncio.sleep(0.05)
    assert q.current is a

    note = q.set_priority(b, 4)  # 1-4 only reorder
    await asyncio.sleep(0.05)
    assert q.current is a and "pausing" not in note

    note = q.set_priority(c, 5)
    await asyncio.sleep(0.05)
    assert "pausing #1" in note
    assert q.current is c and a.state == State.QUEUED and a.resume
    assert [j.name for j in q.jobs] == ["c", "b", "a"]  # running, then b (4), then a (3)

    gate["c"].set()
    await asyncio.sleep(0.05)
    assert c.state == State.DONE and q.current is b
    gate["b"].set()
    await asyncio.sleep(0.05)
    assert q.current is a
    gate["a"].set()
    await asyncio.sleep(0.05)
    assert not q.running and all(j.state == State.DONE for j in (a, b, c))
    assert runs == [("a", False), ("c", False), ("b", False), ("a", True)]


async def test_queue_priority_5_does_not_preempt_urgent_or_stopped(monkeypatch):
    import asyncio
    import fdtui.transfer as t

    gate = asyncio.Event()

    async def fake_job(job, notify, log):
        await gate.wait()

    monkeypatch.setattr(t, "run_lftp_job", fake_job)
    q = TransferQueue(lambda: None, lambda level, m: None)
    a, b = (q.add("up", f"/s/{n}", "/d", n, False, 1, conn=_FakeConn()) for n in "ab")  # type: ignore[arg-type]
    q.set_priority(a, 5)  # queue was stopped: starts it
    await asyncio.sleep(0.05)
    assert q.running and q.current is a
    assert "runs next" in q.set_priority(b, 5)  # a is urgent too: b waits
    await asyncio.sleep(0.05)
    assert q.current is a and b.state == State.QUEUED
    await q.stop()
    assert a.state == State.STOPPED and a.resume and not q.running


def test_remote_jar_path():
    assert remote_jar_path("/home/me", ".config/fdtui/fdt.jar") == "/home/me/.config/fdtui/fdt.jar"
    assert remote_jar_path("/home/me", "~/fdt.jar") == "/home/me/fdt.jar"
    assert remote_jar_path("/home/me", "/opt/fdt.jar") == "/opt/fdt.jar"


# -- IEC sizes, editor, directory info, Java detection ---------------------------------


def test_human_size_iec():
    from fdtui.transfer import human_rate, human_size
    assert human_size(0) == "0 B"
    assert human_size(1023) == "1023 B"
    assert human_size(1024) == "1.0 KiB"
    assert human_size(1536) == "1.5 KiB"
    assert human_size(99.96 * 1024) == "100 KiB"
    assert human_size(1023.6 * 1024) == "1.0 MiB"
    assert human_size(5 * 2**30) == "5.0 GiB"
    assert human_size(3.2 * 2**40) == "3.2 TiB"
    assert human_rate(12.34 * 2**20) == "12.3 MiB/s"
    assert all(len(human_size(n)) <= 8 for n in [2**k - 1 for k in range(1, 60)])


def test_editor_command(monkeypatch):
    import fdtui.config as c
    found = {"vim", "vi"}
    monkeypatch.setattr(c.shutil, "which", lambda n: f"/usr/bin/{n}" if n in found else None)
    assert Config().editor_command() == ["vim"]
    found.add("nano")
    assert Config().editor_command() == ["nano"]
    assert Config(editor="emacs -nw").editor_command() == ["emacs", "-nw"]
    found.clear()
    assert Config().editor_command() is None


def test_local_tree_info(tmp_path):
    from fdtui.info import local_tree_info
    d = tmp_path / "d"
    (d / "sub" / "deeper").mkdir(parents=True)
    (d / "a").write_bytes(b"x" * 1000)
    (d / "sub" / "b").write_bytes(b"y" * 24)
    (d / "sub" / "link").symlink_to(d / "a")
    t = local_tree_info(str(d))
    assert (t.files, t.dirs, t.links, t.size, t.errors) == (2, 2, 1, 1024, [])
    assert t.disk and t.disk > 0


def test_parse_remote_info():
    from fdtui.info import parse_remote_info
    t = parse_remote_info("FDTUI_DIRS 3\nFDTUI_LINKS 0\nFDTUI_FILES 12 4096\nFDTUI_DU 8\nFDTUI_DONE\n")
    assert (t.files, t.dirs, t.size, t.disk, t.errors) == (12, 3, 4096, 8192, [])
    assert parse_remote_info("FDTUI_ERR not a directory: /x\n").errors == ["not a directory: /x"]
    assert parse_remote_info("").errors


@pytest.mark.parametrize("text,major", [
    ('java version "1.8.0_221"', 8), ('openjdk version "21.0.2" 2024-01-16', 21),
    ('openjdk version "28-ea" 2027-03-23', 28), ("openjdk 17.0.9 2023-10-17", 17),
    ("The operation couldn't be completed. Unable to locate a Java Runtime.", None),
])
def test_parse_java_major(text, major):
    from fdtui.java_setup import parse_java_major
    assert parse_java_major(text) == major


def _probe(**kw):
    from fdtui.java_setup import JavaProbe
    return JavaProbe(**{"system": "Linux", "arch": "x86_64", "uid": 1000, "root_cmds": ["sudo"], **kw})


def test_parse_probe_debian():
    from fdtui.java_setup import parse_probe
    p = parse_probe('FDTUI_UNAME Linux x86_64\nFDTUI_OS_ID=debian\nFDTUI_OS_PRETTY_NAME="Debian GNU/Linux 13"\n'
                    "FDTUI_PM apt-get\nFDTUI_UID 1000\nFDTUI_ROOTCMD sudo\n"
                    "FDTUI_AVAIL openjdk-17-jre-headless\nFDTUI_AVAIL openjdk-21-jre-headless\nFDTUI_DONE\n")
    assert not p.ok and p.problem == "no Java" and p.platform == "Debian GNU/Linux 13 (x86_64)"
    p = parse_probe('FDTUI_JAVA_PATH /usr/bin/java\nFDTUI_JAVA java version "1.7.0_80"\nFDTUI_DONE\n')
    assert p.major == 7 and not p.ok and "too old" in p.problem
    p = parse_probe("FDTUI_AVAIL java-21-openjdk-headless.x86_64\n")
    assert p.available == ["java-21-openjdk-headless"]


@pytest.mark.parametrize("kw,package,command", [
    (dict(os_id="debian", managers=["apt-get"], available=["openjdk-17-jre-headless", "openjdk-28-jre-headless"]),
     "openjdk-28-jre-headless", "sudo apt-get update && sudo apt-get install -y openjdk-28-jre-headless"),
    (dict(os_id="ubuntu", managers=["apt-get"]), "default-jre-headless", None),
    (dict(os_id="rocky", os_like=["rhel", "centos", "fedora"], managers=["dnf", "yum"]),
     "java-21-openjdk-headless", "sudo dnf install -y java-21-openjdk-headless"),
    (dict(os_id="centos", managers=["yum"], available=["java-11-openjdk-headless", "java-17-openjdk-headless"]),
     "java-17-openjdk-headless", "sudo yum install -y java-17-openjdk-headless"),
    (dict(os_id="arch", managers=["pacman"], uid=0, root_cmds=[]),
     "jre-openjdk-headless", "pacman -S --needed --noconfirm jre-openjdk-headless"),
    (dict(os_id="alpine", managers=["apk"], root_cmds=["doas"]), "openjdk21-jre-headless",
     "doas apk add openjdk21-jre-headless"),
    (dict(os_id="opensuse-leap", managers=["zypper"], root_cmds=[]), "java-21-openjdk-headless",
     "su root -c 'zypper --non-interactive install java-21-openjdk-headless'"),
    (dict(system="FreeBSD", os_id="freebsd", managers=["pkg"]), "openjdk21", "sudo pkg install -y openjdk21"),
    (dict(system="Darwin", managers=["brew"]), "Eclipse Temurin JDK (Homebrew cask temurin)",
     "brew install --cask temurin"),
    (dict(system="Darwin", managers=[]), "a Java runtime", ""),
    (dict(system="Haiku", managers=[]), "a Java runtime (8 or newer)", ""),
])
def test_plan_install(kw, package, command):
    from fdtui.java_setup import plan_install
    plan = plan_install(_probe(**kw))
    assert plan.package == package
    if command is not None:
        assert plan.command == command


def test_interactive_install_argv():
    from fdtui.java_setup import interactive_install_argv
    argv, env = interactive_install_argv("sudo apt-get install -y x", None, Config())
    assert argv == ["sh", "-c", "sudo apt-get install -y x"] and env == {}
    argv, _ = interactive_install_argv("sudo apt-get install -y x", parse_url("fdt://me@h:2222"), Config())
    assert argv[0] == "ssh" and "-t" in argv and "-T" not in argv
    assert argv[-2:] == ["h", "sh -c 'sudo apt-get install -y x'"]


def test_jar_path_falls_back_to_packaged_jar(tmp_path, monkeypatch):
    import fdtui.config as c
    default, system = tmp_path / "conf" / "fdt.jar", tmp_path / "share" / "fdt.jar"
    monkeypatch.setattr(c, "DEFAULT_JAR", default)
    monkeypatch.setattr(c, "SYSTEM_JAR", system)
    cfg = FdtConfig(jar=str(default))
    assert cfg.jar_path == default  # neither exists: download to the default place
    system.parent.mkdir()
    system.write_bytes(b"PK")
    assert cfg.jar_path == system
    default.parent.mkdir()
    default.write_bytes(b"PK")
    assert cfg.jar_path == default  # the user's own copy wins
    assert FdtConfig(jar=str(tmp_path / "custom.jar")).jar_path == tmp_path / "custom.jar"


@pytest.mark.parametrize("direction,is_dir,threads,resume,expect", [
    ("down", False, 3, False, ["set file:use-fallocate no", "set pget:min-chunk-size 16M", 'pget -n 3 "/r/f" -o "/l/f"']),
    ("down", False, 2, True, ["set file:use-fallocate no", "set pget:min-chunk-size 16M", 'pget -n 2 -c "/r/f" -o "/l/f"']),
    ("down", True, 4, True, ["set file:use-fallocate no", "set pget:min-chunk-size 16M", 'mirror --continue --use-pget-n=4 "/r/f" "/l/f"']),
    ("down", False, 1, False, ['get "/r/f" -o "/l/f"']),
    ("up", False, 1, False, ['put "/r/f" -o "/l/f"']),
])
async def test_lftp_job_pget_commands(monkeypatch, direction, is_dir, threads, resume, expect):
    import fdtui.transfer as t
    from fdtui.transfer import Job

    seen: list[list[str]] = []

    async def fake_batch(session, commands, on_tick=None, interval=0.5):
        seen.append(commands)

    async def fake_walk(job):
        return [WalkItem("f", False, 10)]

    monkeypatch.setattr(t, "run_lftp_batch", fake_batch)
    monkeypatch.setattr(t, "_walk", fake_walk)

    class conn(_FakeConn):
        fs = None

    job = Job(1, direction, "f", "/r/f", "/l", is_dir, conn(), threads=threads, resume=resume)  # type: ignore[arg-type]
    await t.run_lftp_job(job, lambda: None, lambda level, m: None)
    assert seen == [expect]


async def test_queue_sets_threads_for_sftp_downloads_only(monkeypatch):
    import asyncio
    import fdtui.transfer as t

    used: dict[str, int] = {}

    async def fake_job(job, notify, log):
        used[job.name] = job.threads

    monkeypatch.setattr(t, "run_lftp_job", fake_job)
    q = TransferQueue(lambda: None, lambda level, m: None)
    assert q.sftp_threads == 2
    q.sftp_threads = 5

    class ftp(_FakeConn):
        class info:
            is_fdt = False
            scheme = "ftp"

    q.add("down", "/r/a", "/l", "a", False, 1, conn=_FakeConn())  # type: ignore[arg-type]
    q.add("up", "/l/b", "/r", "b", False, 1, conn=_FakeConn())  # type: ignore[arg-type]
    q.add("down", "/r/c", "/l", "c", False, 1, conn=ftp())  # type: ignore[arg-type]
    q.start()
    for _ in range(50):
        await asyncio.sleep(0.01)
        if not q.running:
            break
    assert used == {"a": 5, "b": 1, "c": 1}


def test_local_size_counts_allocated_blocks_for_pget(tmp_path):
    from fdtui.transfer import _local_size

    f = tmp_path / "sparse.bin"
    with f.open("wb") as fh:
        fh.seek(10 * 1024 * 1024 - 1)
        fh.write(b"x")  # 10 MiB long, almost nothing written
    (tmp_path / "sparse.bin.lftp-pget-status").write_text("size=1\n")
    assert _local_size(str(f)) == 10 * 1024 * 1024
    assert _local_size(str(f), allocated=True) < 1024 * 1024
    assert _local_size(str(tmp_path), allocated=True) < 1024 * 1024  # status file not counted


def test_sftp_threads_config(tmp_path):
    p = tmp_path / "c.conf"
    assert load_config(p).sftp_threads == 2
    p.write_text("[transfer]\nsftp_threads = 6\n")
    assert load_config(p).sftp_threads == 6
    p.write_text("[transfer]\nsftp_threads = 0\n")
    with pytest.raises(ValueError):
        load_config(p)


async def test_verify_retries_transient_ssh_errors(monkeypatch):
    import fdtui.verify as v

    calls = []

    async def flaky(info, cfg, parent, rels):
        calls.append(1)
        if len(calls) < 2:
            raise v.VerifyUnavailable("ssh failed: Connection reset by ::1 port 22")
        return {"f": "abc"}

    async def no_sleep(_):
        return None

    monkeypatch.setattr(v, "_hash_remote_once", flaky)
    monkeypatch.setattr(v.asyncio, "sleep", no_sleep)
    assert await v._hash_remote(None, None, "/", ["f"]) == {"f": "abc"} and len(calls) == 2

    async def denied(info, cfg, parent, rels):
        calls.append(1)
        raise v.VerifyUnavailable("ssh failed: Permission denied (publickey)")

    calls.clear()
    monkeypatch.setattr(v, "_hash_remote_once", denied)
    with pytest.raises(v.VerifyUnavailable):
        await v._hash_remote(None, None, "/", ["f"])
    assert len(calls) == 1  # not retried


def test_arrived_counts_complete_new_files(tmp_path):
    import time as _time
    from fdtui.transfer import _arrived

    since = _time.time() - 1
    (tmp_path / "a").write_bytes(b"x" * 5)
    (tmp_path / "b").write_bytes(b"x" * 2)  # still being written
    batch = Batch(str(tmp_path), ["/r/a", "/r/b", "/r/c"], 15, sizes=[5, 5, 5])
    assert _arrived(batch, since) == (1, 5)
    assert _arrived(batch, _time.time() + 10) == (0, 0)  # older than the batch: not counted


async def test_fdt_download_shows_phases_and_file_count(tmp_path, monkeypatch):
    import asyncio
    import fdtui.transfer as t
    from fdtui.transfer import Job

    seen: list[str] = []
    dest = tmp_path / "dst"
    dest.mkdir()

    class server:
        async def start(self):
            pass

        async def stop(self):
            pass

    class conn(_FakeConn):
        fdt_server = server()
        cfg = None

        class info:
            is_fdt = True
            host = "h"

    async def fake_walk(job):
        return [WalkItem("many", True, 0)] + [WalkItem(f"many/f{i}", False, 3) for i in range(4)]

    async def fake_client(cfg, host, batch, pull, log, on_progress):
        assert pull and batch.sizes == [3, 3, 3, 3]
        await asyncio.sleep(0.05)
        for i in range(4):
            (dest / "many" / f"f{i}").write_bytes(b"abc")
            if i == 1:
                await asyncio.sleep(1.3)  # let the watcher see 2 of 4

    monkeypatch.setattr(t, "_walk", fake_walk)
    monkeypatch.setattr(t.fdt, "run_client", fake_client)
    (dest / "many").mkdir()
    job = Job(1, "down", "many", "/r/many", str(dest), True, conn())  # type: ignore[arg-type]
    logs: list[str] = []
    await t.run_fdt_job(job, lambda: seen.append(job.detail), lambda level, m: logs.append(m))
    assert "starting FDT server" in seen and "listing files" in seen and "connecting" in seen
    assert "2/4 files" in seen
    assert any("4 file(s), 12 B" in m for m in logs)
    assert job.detail == "" and job.done_bytes == 12


async def test_copy_dialog_enter_queues_and_starts():
    from textual.app import App
    from fdtui.ui.dialogs import CopyDialog

    class A(App):
        result = None

        def on_mount(self):
            self.push_screen(CopyDialog("msg", verify=False, can_verify=True),
                             lambda r: setattr(self, "result", r))

    app = A()
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
    assert app.result == ("start", False)


async def test_ctrl_f_search_moves_and_marks_while_typing(tmp_path):
    from fdtui.app import FdtuiApp
    from fdtui.ui.search import SearchBar

    for n in ["alpha.txt", "beta.log", "gamma.txt", "delta.txt"]:
        (tmp_path / n).write_text("x")
    app = FdtuiApp(Config(), None, str(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(0.3)
        app.left.focus_table()
        await pilot.press("ctrl+f", "t", "x", "t")
        await pilot.pause()
        assert isinstance(app.focused, SearchBar)
        assert [e.name for e in app.left._visible()] == ["alpha.txt", "delta.txt", "gamma.txt"]
        assert app.left.current_name() == "alpha.txt"
        await pilot.press("down", "insert")  # mark delta.txt; the cursor moves on
        await pilot.pause()
        assert app.left.marked == {"delta.txt"} and app.left.current_name() == "gamma.txt"
        await pilot.press("up")
        await pilot.pause()
        assert app.left.current_name() == "delta.txt" and isinstance(app.focused, SearchBar)
        await pilot.press("p")  # a letter bound by the app still types into the search
        await pilot.pause()
        assert app.left.filter == "txtp"
        await pilot.press("backspace", "enter")
        await pilot.pause()
        assert app.left.filter == "txt" and app.focused is app.left.table


async def test_question_mark_opens_help_but_types_in_search(tmp_path):
    from fdtui.app import FdtuiApp

    (tmp_path / "a.txt").write_text("x")
    app = FdtuiApp(Config(), None, str(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(0.3)
        app.left.focus_table()
        await pilot.press("question_mark")
        await pilot.pause()
        assert type(app.screen).__name__ == "HelpScreen"
        await pilot.press("escape")
        await pilot.pause()
        app.left.focus_table()
        await pilot.press("ctrl+f", "a", "question_mark")
        await pilot.pause()
        assert app.left.filter == "a?" and type(app.screen).__name__ == "Screen"
