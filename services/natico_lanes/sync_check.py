"""Verified push-back for lane records: rclone copy, then rclone check, zero errors required.

Safety rules (enforced in code, and tested):
- Only `copy` and `check` are ever run. Never `sync`, `move`, `delete` or `purge`.
- Excludes heavy media and binaries from the push.
- Logs each run to the changelog. A failed check says DO NOT WIPE OR ARCHIVE.
"""
from __future__ import annotations

import datetime as _dt
import os
import subprocess
from pathlib import Path

FORBIDDEN_VERBS = ("sync", "move", "delete", "purge")
EXCLUDES = ["**/.DS_Store", "*.pdf", "*.mp3", "*.mp4", "*.zip"]


def build_commands(local: str, remote: str, log_dir: str, stamp: str) -> list[list[str]]:
    push_log = str(Path(log_dir) / f"rclone_push_lanes_{stamp}.log")
    check_log = str(Path(log_dir) / f"rclone_check_lanes_{stamp}.log")
    ex = [x for pat in EXCLUDES for x in ("--exclude", pat)]
    copy = ["rclone", "copy", local, remote, *ex, "--transfers=4", "--checkers=8",
            "--log-file", push_log, "--log-level", "INFO"]
    check = ["rclone", "check", local, remote, "--one-way", *ex,
             "--log-file", check_log, "--log-level", "NOTICE"]
    return [copy, check]


def assert_safe(commands: list[list[str]]) -> None:
    for cmd in commands:
        verb = cmd[1]
        if verb in FORBIDDEN_VERBS:
            raise RuntimeError(f"forbidden rclone verb: {verb}")


def status_line(check_rc: int, stamp: str, push_log: str, check_log: str) -> str:
    if check_rc == 0:
        state = "PASS (0 errors)"
    else:
        state = f"FAIL (exit={check_rc}) DO NOT WIPE OR ARCHIVE LOCAL FILES"
    return f"- **{stamp} [LANES_PUSH_VERIFY]:** {state} | Push: `{Path(push_log).name}` | Check: `{Path(check_log).name}`"


def run(local: str, remote: str, log_dir: str, changelog: str) -> int:
    stamp = _dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    cmds = build_commands(local, remote, log_dir, stamp)
    assert_safe(cmds)
    if not Path(local).is_dir():
        raise RuntimeError(f"lanes folder not found: {local}")
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    copy_cmd, check_cmd = cmds
    push = subprocess.run(copy_cmd, creationflags=_nowin())
    check = subprocess.run(check_cmd, creationflags=_nowin())
    rc = check.returncode if push.returncode == 0 else (push.returncode or 1)
    line = status_line(rc, stamp, copy_cmd[copy_cmd.index("--log-file") + 1], check_cmd[check_cmd.index("--log-file") + 1])
    with open(changelog, "a", encoding="utf-8") as f:
        f.write("\n" + line + "\n")
    return rc


def _nowin() -> int:
    return 0x08000000 if os.name == "nt" else 0
