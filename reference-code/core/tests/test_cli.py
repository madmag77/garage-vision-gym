import io
import json

import pytest

from gymcore.cli import main

from fakes import COACHING_SEED, TOKEN


def test_token_prints_a_long_random_token(capsys):
    assert main(["token"]) == 0
    first = capsys.readouterr().out.strip()
    main(["token"])
    assert len(first) >= 40 and first != capsys.readouterr().out.strip()


def test_missing_settings_are_a_clear_error(capsys, monkeypatch):
    monkeypatch.delenv("GYM_DATABASE_URL", raising=False)
    monkeypatch.delenv("GYM_API_TOKEN", raising=False)
    assert main(["migrate"]) == 2
    assert "GYM_DATABASE_URL" in capsys.readouterr().err


@pytest.mark.db
def test_migrate(db_url, monkeypatch):
    monkeypatch.setenv("GYM_DATABASE_URL", db_url)
    monkeypatch.setenv("GYM_API_TOKEN", TOKEN)
    assert main(["migrate"]) == 0  # already at head: a no-op


@pytest.fixture
def settings_env(monkeypatch):
    """Settings for commands that stop before touching the database (the address is never connected to)."""
    monkeypatch.setenv("GYM_DATABASE_URL", "postgresql+asyncpg://gym:x@127.0.0.1:1/gym")
    monkeypatch.setenv("GYM_API_TOKEN", TOKEN)


def _stdin(monkeypatch, text: str) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(text))


def test_coaching_set_refuses_an_unknown_exercise(settings_env, monkeypatch, capsys):
    _stdin(monkeypatch, json.dumps(COACHING_SEED))
    assert main(["coaching", "set", "zumba"]) == 2
    assert "unknown exercise 'zumba'" in capsys.readouterr().err
    assert main(["coaching", "show", "zumba"]) == 2


def test_coaching_set_refuses_an_invalid_record(settings_env, monkeypatch, capsys):
    _stdin(monkeypatch, '{"cues": ["Flat back"], "targets": {"lowering": "slow"}}')
    assert main(["coaching", "set", "dumbbell_row"]) == 2
    assert "lowering" in capsys.readouterr().err
    _stdin(monkeypatch, "not json")
    assert main(["coaching", "set", "dumbbell_row"]) == 2
    assert "invalid coaching record" in capsys.readouterr().err


@pytest.mark.db
def test_coaching_set_then_show(db_url, monkeypatch, capsys):
    monkeypatch.setenv("GYM_DATABASE_URL", db_url)
    monkeypatch.setenv("GYM_API_TOKEN", TOKEN)
    _stdin(monkeypatch, json.dumps(COACHING_SEED))
    assert main(["coaching", "set", "dumbbell_row"]) == 0  # an empty database: the catalogue is synced first
    record = json.loads(capsys.readouterr().out)
    assert record["cues"] == COACHING_SEED["cues"] and record["targets"] == {"lowering": 1.5, "twist": 6.0}
    assert main(["coaching", "show"]) == 0
    assert json.loads(capsys.readouterr().out) == {"dumbbell_row": record}
    assert main(["coaching", "show", "dumbbell_row"]) == 0
    assert json.loads(capsys.readouterr().out) == record
    assert main(["coaching", "show", "squat"]) == 1
    assert "no coaching for squat" in capsys.readouterr().err


def test_coaching_set_refuses_a_target_that_is_not_a_check_of_the_exercise(settings_env, monkeypatch, capsys):
    _stdin(monkeypatch, '{"cues": [], "targets": {"min_lower_s": 1.5}}')
    assert main(["coaching", "set", "dumbbell_row"]) == 2  # before the database (port 1 would be exit 3)
    assert capsys.readouterr().err == (
        "gymcore: dumbbell_row has no check(s) min_lower_s; its checks: lowering, twist\n"
    )
    _stdin(monkeypatch, '{"cues": [], "targets": {"lowering": -5}}')
    assert main(["coaching", "set", "dumbbell_row"]) == 2
    assert capsys.readouterr().err == "gymcore: dumbbell_row: lowering must be more than 0 s, got -5\n"


def test_coaching_set_refuses_stdin_that_is_not_utf8(settings_env, monkeypatch, capsys):
    class Binary:
        def read(self):
            return b"\xff\xfe".decode("utf-8")

    monkeypatch.setattr("sys.stdin", Binary())
    assert main(["coaching", "set", "dumbbell_row"]) == 2
    assert "invalid coaching record" in capsys.readouterr().err


def test_coaching_with_the_database_down_exits_3(settings_env, monkeypatch, capsys):
    assert main(["coaching", "show"]) == 3  # the settings' address (port 1) refuses connections
    assert "gymcore: database unavailable:" in capsys.readouterr().err
    _stdin(monkeypatch, json.dumps(COACHING_SEED))
    assert main(["coaching", "set", "dumbbell_row"]) == 3
    assert "gymcore: database unavailable:" in capsys.readouterr().err
