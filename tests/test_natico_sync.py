from services.natico_lanes.sync_check import build_commands, assert_safe, status_line


def test_commands_never_use_destructive_verbs():
    cmds = build_commands("D:/LifeDrive/10_LANES", "Libby_live:Natico/10_LANES", "D:/LifeDrive/00_INDEX_AND_LOGS", "2026-12-07_000000")
    assert [c[1] for c in cmds] == ["copy", "check"]
    assert_safe(cmds)


def test_assert_safe_refuses_sync():
    try:
        assert_safe([["rclone", "sync", "a", "b"]])
    except RuntimeError:
        return
    raise AssertionError("sync was allowed")


def test_check_uses_one_way_and_excludes_media():
    _, check = build_commands("a", "b", "logs", "s")
    assert "--one-way" in check
    assert "*.mp4" in check


def test_pass_and_fail_status_lines():
    ok = status_line(0, "s", "logs/p.log", "logs/c.log")
    bad = status_line(3, "s", "logs/p.log", "logs/c.log")
    assert "PASS (0 errors)" in ok
    assert "DO NOT WIPE OR ARCHIVE" in bad
