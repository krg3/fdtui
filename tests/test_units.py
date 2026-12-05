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
from fdtui.transfer import TransferQueue  # noqa: E402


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


def test_queue_priority():
    q = TransferQueue(lambda: None, lambda l, m: None)
    jobs = [q.add("up", f"/s/{n}", "/d", n, False, 1, conn=None) for n in "abc"]  # type: ignore[arg-type]
    assert q.move(jobs[2], -1) and [j.name for j in q.jobs] == ["a", "c", "b"]
    assert not q.move(jobs[0], -1)
    assert q.move(jobs[0], 5) and [j.name for j in q.jobs] == ["c", "b", "a"]


def test_remote_jar_path():
    assert remote_jar_path("/home/me", ".config/fdtui/fdt.jar") == "/home/me/.config/fdtui/fdt.jar"
    assert remote_jar_path("/home/me", "~/fdt.jar") == "/home/me/fdt.jar"
    assert remote_jar_path("/home/me", "/opt/fdt.jar") == "/opt/fdt.jar"
