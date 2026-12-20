from datetime import UTC, datetime
from pathlib import Path

import pytest

from gymcore.config import DEFAULT_EXERCISES, Settings, Timing
from gymcore.timeutil import iso, iso_dt, to_dt, to_t

TOKEN = "x" * 40


def test_settings_from_env_with_defaults():
    s = Settings.from_env({"GYM_DATABASE_URL": "postgresql+asyncpg://u:p@127.0.0.1:5433/gym", "GYM_API_TOKEN": TOKEN})
    assert s.port == 8090 and s.host == "0.0.0.0" and s.vision_url == "http://127.0.0.1:8091"
    assert s.exercises_file == DEFAULT_EXERCISES and DEFAULT_EXERCISES.is_file()
    assert s.timing == Timing() and s.timing.set_gap_s == 8.0 and s.timing.grace_s == 12.0
    assert s.timing.idle_timeout_s == 1200.0


def test_settings_overrides():
    s = Settings.from_env({
        "GYM_DATABASE_URL": "db", "GYM_API_TOKEN": TOKEN, "GYM_PORT": "9000", "GYM_VISION_URL": "http://v:1",
        "GYM_SET_GAP_S": "10", "GYM_DASHBOARD_DIR": "/app/dashboard",
    })  # fmt: skip
    assert s.port == 9000 and s.vision_url == "http://v:1" and s.timing.set_gap_s == 10.0
    assert s.dashboard_dir == Path("/app/dashboard")


def test_secrets_have_no_defaults():
    with pytest.raises(ValueError, match="GYM_DATABASE_URL, GYM_API_TOKEN"):
        Settings.from_env({})
    with pytest.raises(ValueError, match="at least 32"):
        Settings.from_env({"GYM_DATABASE_URL": "db", "GYM_API_TOKEN": "short"})


def test_time_helpers():
    t = 1_800_000_000.25
    assert to_dt(t) == datetime(2027, 1, 15, 8, 0, 0, 250000, tzinfo=UTC)
    assert to_t(to_dt(t)) == t
    assert iso(t) == "2027-01-15T08:00:00.250Z" and iso(None) is None
    assert iso_dt(to_dt(t)) == "2027-01-15T08:00:00.250Z" and iso_dt(None) is None
