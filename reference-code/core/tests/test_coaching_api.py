"""GET/PUT /coaching (form-feedback spec §3; no /api prefix, as every other route)."""

import pytest

from fakes import COACHING_SEED

pytestmark = pytest.mark.db


@pytest.mark.parametrize("method, path", [("GET", "/coaching"), ("GET", "/coaching/squat"),
                                          ("PUT", "/coaching/squat"), ("GET", "/coaching/squat/history")])  # fmt: skip
def test_coaching_needs_the_token(stack, method, path):
    assert stack.client.request(method, path, json=COACHING_SEED).status_code == 401


def test_put_then_read_the_current_version_and_the_history(stack):
    live = stack.state()
    first = stack.call("PUT", "/coaching/dumbbell_row", {k: v for k, v in COACHING_SEED.items() if k != "source"})
    assert first["cues"] == COACHING_SEED["cues"] and first["source"] == "manual"
    assert first["targets"] == {"lowering": 1.5, "twist": 6.0} and first["note"] == COACHING_SEED["note"]
    second = stack.call(
        "PUT",
        "/coaching/dumbbell_row",
        {"cues": ["Elbow to your back pocket"], "targets": {"lowering": 2}, "source": "analysis"},
    )
    assert second["source"] == "analysis" and second["note"] is None
    assert stack.get("/coaching/dumbbell_row") == second
    assert stack.get("/coaching") == {"dumbbell_row": second}
    assert stack.get("/coaching/dumbbell_row/history") == [second, first]
    assert stack.state() == live  # a new version changes the live view only when the exercise is next chosen


def test_an_unknown_exercise_or_a_missing_record_is_404(stack):
    assert "zumba" in stack.call("PUT", "/coaching/zumba", COACHING_SEED, status=404)["detail"]
    stack.get("/coaching/zumba", status=404)
    stack.get("/coaching/zumba/history", status=404)
    assert "no coaching for squat" in stack.get("/coaching/squat", status=404)["detail"]
    assert stack.get("/coaching") == {}
    assert stack.get("/coaching/squat/history") == []


@pytest.mark.parametrize("change, where", [
    ({"cues": ["One", "Two", "Three", "Four", "Five"]}, "cues"),
    ({"cues": [""]}, "cues"),
    ({"cues": ["x" * 61]}, "cues"),
    ({"targets": {"lowering": 1.5, "Torso-Rise": 3}}, "Torso-Rise"),
    ({"targets": {"lowering": "2"}}, "lowering"),
    ({"source": "ai"}, "source"),
])  # fmt: skip
def test_an_invalid_body_is_422_with_the_reason_and_stores_nothing(stack, change, where):
    detail = stack.call("PUT", "/coaching/dumbbell_row", {**COACHING_SEED, **change}, status=422)["detail"]
    assert any(where in [str(part) for part in d["loc"]] for d in detail), detail
    assert stack.get("/coaching") == {}


@pytest.mark.parametrize("slug, targets, named", [
    ("dumbbell_row", {"min_lower_s": 1.5}, "its checks: lowering, twist"),  # an old record's target
    ("dumbbell_row", {"lowering": 1.5, "lean_back": 10}, "its checks: lowering, twist"),  # the press's
    ("romanian_deadlift", {"lowering": 1.5}, "its checks: none"),
])  # fmt: skip
def test_a_target_that_is_not_a_check_of_the_exercise_is_refused(stack, slug, targets, named):
    detail = stack.call("PUT", f"/coaching/{slug}", {"cues": [], "targets": targets}, status=422)["detail"]
    stale = ", ".join(sorted(set(targets) - {"lowering", "twist"} if slug == "dumbbell_row" else targets))
    assert detail == f"{slug} has no check(s) {stale}; {named}"
    assert stack.get("/coaching") == {}


def test_a_target_out_of_its_checks_range_is_refused(stack):
    detail = stack.call("PUT", "/coaching/dumbbell_row", {"cues": [], "targets": {"lowering": -5}}, status=422)
    assert detail["detail"] == "dumbbell_row: lowering must be more than 0 s, got -5"
    detail = stack.call("PUT", "/coaching/overhead_press", {"cues": [], "targets": {"lockout": 190}}, status=422)
    assert detail["detail"] == "overhead_press: lockout must be 0-180°, got 190"
    assert stack.get("/coaching") == {}


def test_a_target_for_each_check_of_the_exercise_is_taken(stack):
    record = stack.call("PUT", "/coaching/overhead_press", {"cues": [], "targets": {"lean_back": 12, "lockout": 160}})
    assert record["targets"] == {"lean_back": 12.0, "lockout": 160.0}


@pytest.mark.parametrize("method, path", [("GET", "/coaching"), ("GET", "/coaching/squat"),
                                          ("PUT", "/coaching/squat"), ("GET", "/coaching/squat/history")])  # fmt: skip
def test_an_offline_database_is_503_and_a_refusal_is_500(stack, method, path):
    body = {"cues": ["Chest up"], "targets": {}}  # valid for the squat, which has no checks to target
    real = stack.core.db.sessions

    def down():
        raise ConnectionRefusedError("Postgres is down (test)")

    stack.core.db.sessions = down
    assert "unavailable" in stack.call(method, path, body, status=503)["detail"]

    def refuses():
        raise ValueError("refused (test)")

    stack.core.db.sessions = refuses
    assert "refused it" in stack.call(method, path, body, status=500)["detail"]
    stack.core.db.sessions = real
