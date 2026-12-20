"""deploy/backup/pg-backup.sh with a fake pg_dump: retention (14 days), the 5 GB size cap and the 2 GB free-space
check (user decision A), each scaled down to what a test can create."""

import os
import stat
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "backup" / "pg-backup.sh"
FAKE_PG_DUMP = """#!/bin/sh
while [ $# -gt 0 ]; do case "$1" in -f) out=$2; shift 2 ;; *) shift ;; esac; done
[ -n "${FAIL:-}" ] && exit 1
echo dump > "$out"
"""


def _env(tmp_path: Path, fail: bool = False, pg_dump: str = FAKE_PG_DUMP, **settings: str) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "pg_dump"
    fake.write_text(pg_dump)
    fake.chmod(0o755)
    return {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "BACKUP_DIR": str(tmp_path / "backups"),
            "BACKUP_KEEP_DAYS": "14", "BACKUP_MIN_FREE_MB": "1", "PGDATABASE": "gym", **({"FAIL": "1"} if fail else {}),
            **settings}  # fmt: skip


def _run(tmp_path: Path, fail: bool = False, **settings: str) -> subprocess.CompletedProcess:
    env = _env(tmp_path, fail, **settings)
    return subprocess.run(["sh", str(SCRIPT), "--once"], env=env, capture_output=True, text=True)


def _daemon(tmp_path: Path, seconds: float, until=None, **kwargs) -> str:
    """The script as the container runs it (a loop, BACKUP_AT far from now) for at most `seconds`; its output."""
    env = _env(tmp_path, BACKUP_AT="25:61", **kwargs)
    log = tmp_path / "daemon.log"
    with log.open("w") as out:
        proc = subprocess.Popen(["sh", str(SCRIPT)], env=env, stdout=out, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and not (until and until()):
            time.sleep(0.05)
        proc.terminate()
        proc.wait(5)
    return log.read_text()


def _dumps(backups: Path) -> list[str]:
    return sorted(p.name for p in backups.iterdir() if p.name.endswith(".dump"))


def _old_dump(backups: Path, name: str, days: float, size: int = 3) -> Path:
    path = backups / name
    path.write_bytes(b"x" * size)
    stamp = time.time() - days * 86400
    os.utime(path, (stamp, stamp))
    return path


def test_one_backup_and_old_ones_pruned(tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    old = _old_dump(backups, "gym-20000101T033000Z.dump", 20)
    recent = _old_dump(backups, "gym-20000102T033000Z.dump", 3)
    result = _run(tmp_path)
    assert result.returncode == 0, result.stderr
    names = sorted(p.name for p in backups.iterdir())
    assert old.name not in names and recent.name in names
    (new,) = [n for n in names if n != recent.name]
    assert new.startswith("gym-") and new.endswith("Z.dump") and (backups / new).read_text() == "dump\n"


def test_a_failed_dump_leaves_nothing_behind(tmp_path):
    (tmp_path / "backups").mkdir()
    result = _run(tmp_path, fail=True)
    assert result.returncode == 1 and "pg_dump failed" in result.stderr
    assert list((tmp_path / "backups").iterdir()) == []


def test_dumps_beyond_the_size_cap_go_oldest_first(tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    kept = [_old_dump(backups, f"gym-2000010{d}T033000Z.dump", 4 - d, 400_000) for d in (3, 2)]  # 1 and 2 days old
    oldest = _old_dump(backups, "gym-20000101T033000Z.dump", 3, 400_000)
    result = _run(tmp_path, BACKUP_MAX_TOTAL_MB="1")  # the new dump + two 400 kB ones fit; the third does not
    assert result.returncode == 0, result.stderr
    assert not oldest.exists() and all(p.exists() for p in kept) and len(list(backups.iterdir())) == 3
    assert "BACKUP_MAX_TOTAL_MB" in result.stdout


def test_the_newest_dump_is_kept_even_over_the_cap(tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    older = _old_dump(backups, "gym-20000101T033000Z.dump", 1, 2_000_000)
    result = _run(tmp_path, BACKUP_MAX_TOTAL_MB="1")  # the new (tiny) dump stays; the 2 MB one is over the cap
    assert result.returncode == 0, result.stderr
    (left,) = list(backups.iterdir())
    assert left.name != older.name and left.read_text() == "dump\n"


def test_a_full_disk_skips_the_dump_and_says_so(tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    result = _run(tmp_path, BACKUP_MIN_FREE_MB=str(10**9))
    assert result.returncode == 1 and "skipped" in result.stderr and "MB free" in result.stderr
    assert list(backups.iterdir()) == []


def test_other_files_in_the_backup_directory_are_left_alone(tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    notes = _old_dump(backups, "README.txt", 30)
    other = _old_dump(backups, "other-20000101T033000Z.dump", 30, 2_000_000)
    result = _run(tmp_path, BACKUP_MAX_TOTAL_MB="1")
    assert result.returncode == 0, result.stderr
    assert notes.exists() and other.exists()


def test_exactly_keep_days_of_dumps_are_kept(tmp_path):
    """BACKUP_KEEP_DAYS=14 keeps the dumps of the last 14 days: one made 14 days ago goes (find -mtime +14 kept it
    until it was 15 days old)."""
    backups = tmp_path / "backups"
    backups.mkdir()
    day14 = _old_dump(backups, "gym-20000101T033000Z.dump", 14)
    day13 = _old_dump(backups, "gym-20000102T033000Z.dump", 13)
    result = _run(tmp_path)
    assert result.returncode == 0, result.stderr
    assert not day14.exists() and day13.exists()


def test_dumps_are_private(tmp_path):
    (tmp_path / "backups").mkdir()
    assert _run(tmp_path).returncode == 0
    (dump,) = (tmp_path / "backups").iterdir()
    assert stat.S_IMODE(dump.stat().st_mode) == 0o600


def test_a_missed_daily_run_is_made_up_at_once(tmp_path):
    """The box was off (or the container down) at 03:30: with the newest dump older than 26 h, the loop dumps now."""
    backups = tmp_path / "backups"
    backups.mkdir()
    _old_dump(backups, "gym-20000101T033000Z.dump", 1.2)
    out = _daemon(tmp_path, 10, until=lambda: len(_dumps(backups)) == 2)
    assert len(_dumps(backups)) == 2, out
    assert "older than 26 h" in out


def test_no_extra_dump_while_the_newest_is_recent(tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    _old_dump(backups, "gym-20000101T033000Z.dump", 1.0)  # 24 h: the 03:30 run is still to come
    out = _daemon(tmp_path, 1.5)
    assert _dumps(backups) == ["gym-20000101T033000Z.dump"], out


def test_a_failing_catch_up_is_not_retried_at_once(tmp_path):
    (tmp_path / "backups").mkdir()
    out = _daemon(tmp_path, 1.5, fail=True)
    assert out.count("pg_dump failed") == 1, out


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes into a read-only directory")
def test_a_failing_step_fails_the_run_in_the_loop_too(tmp_path):
    """The loop used to call `backup || true`, which turns set -e off inside the function: a failed rename was
    reported as a dump written. Each run is its own shell now."""
    backups = tmp_path / "backups"
    backups.mkdir()
    read_only = FAKE_PG_DUMP.replace('echo dump > "$out"', 'echo dump > "$out"; chmod 555 "$(dirname "$out")"')
    try:
        out = _daemon(tmp_path, 10, until=lambda: "failed" in (tmp_path / "daemon.log").read_text(),
                      pg_dump=read_only)  # fmt: skip
    finally:
        backups.chmod(0o755)
    assert "backup: wrote" not in out and "backup: failed" in out, out


PULL = SCRIPT.with_name("pull-backups.sh")


def test_the_mac_keeps_the_newest_dumps_and_every_months_first(tmp_path):
    days = ["20261001", "20261015", "20261031", "20261101", "20261102", "20261103", "20261201", "20261202"]
    for day in days:
        (tmp_path / f"gym-{day}T033000Z.dump").write_text("dump")
    (tmp_path / "notes.txt").write_text("not a dump: left alone")
    env = {**os.environ, "PULL_KEEP": "3"}
    out = subprocess.run(["sh", str(PULL), "--prune", str(tmp_path)], env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    kept = sorted(p.name[4:12] for p in tmp_path.glob("gym-*.dump"))
    # the newest 3 (11-03, 12-01, 12-02), plus October's and November's first
    assert kept == ["20261001", "20261101", "20261103", "20261201", "20261202"]
    assert (tmp_path / "notes.txt").exists() and "removing gym-20261015T033000Z.dump" in out.stdout
    again = subprocess.run(["sh", str(PULL), "--prune", str(tmp_path)], env=env, capture_output=True, text=True)
    assert again.stdout == ""  # nothing more to remove


def test_pulling_needs_a_host_and_a_folder(tmp_path):
    out = subprocess.run(["sh", str(PULL), "box"], capture_output=True, text=True)
    assert out.returncode == 2 and "usage" in out.stderr
