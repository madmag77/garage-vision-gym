import uuid

import pytest

from fakes import T0, TOKEN, recording, rep

pytestmark = pytest.mark.db


def test_healthz_is_open(stack):
    r = stack.client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "version": "0.1.0", "db": True, "vision": False, "state": "idle"}


def test_the_api_description_and_docs_are_not_served(stack):
    for path in ("/openapi.json", "/docs", "/redoc"):  # the route list is no one's business without the token
        assert stack.client.get(path).status_code == 404, path


U1 = "00000000-0000-0000-0000-000000000001"
ROUTES = [("GET", "/sessions/current"), ("POST", "/sessions"), ("GET", "/sessions"), ("GET", "/exercises"),
          ("PUT", f"/sessions/{U1}/health-workout"), ("POST", "/sessions/current/set/start"),
          ("PATCH", f"/sets/{U1}"), ("DELETE", f"/sets/{U1}"), ("POST", f"/sessions/{U1}/sets"),
          ("PATCH", f"/exercise_blocks/{U1}"), ("POST", "/internal/vision/events"),
          ("GET", "/internal/latency"), ("POST", "/sessions/current/heart-rate")]  # fmt: skip


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN}])
def test_everything_else_needs_the_token(stack, headers):
    for method, path in ROUTES:
        r = stack.client.request(method, path, headers=headers)
        assert r.status_code == 401, (method, path)
        assert r.headers["www-authenticate"] == "Bearer"


def test_commands_without_a_workout_conflict(stack):
    assert stack.state()["state"] == "idle"
    for path, body in [("/sessions/current/exercise", {"slug": "squat"}), ("/sessions/current/weight",
                       {"kg": 50}), ("/sessions/current/set/end", None), ("/sessions/current/end", None)]:  # fmt: skip
        assert stack.post(path, body, status=409)["detail"] == "no workout in progress"


def test_start_is_idempotent(stack):
    first = stack.post("/sessions", status=201)
    again = stack.post("/sessions", status=200)
    assert first["session"]["id"] == again["session"]["id"] and again["state"] == "watching"


def test_bad_input_is_422(stack):
    stack.post("/sessions", status=201)
    assert "exercise first" in stack.post("/sessions/current/weight", {"kg": 50}, status=409)["detail"]
    assert "zumba" in stack.post("/sessions/current/exercise", {"slug": "zumba"}, status=422)["detail"]
    stack.post("/sessions/current/weight", {"kg": 600}, status=422)
    stack.post("/sessions/current/weight", {"kg": 50, "source": "auto"}, status=422)
    stack.post("/sessions/current/end", {"reason": "timeout"}, status=422)
    stack.get("/sessions/not-a-uuid", status=422)
    stack.get(f"/sessions/{uuid.uuid4()}", status=404)


def test_weights_from_the_dashboard(stack):
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    view = stack.post("/sessions/current/weight", {"kg": 60})
    assert view["next"] == {"position": 1, "weight_kg": 60.0, "weight_source": "dashboard"}


def test_choosing_an_exercise_logs_what_and_which_client(stack, caplog):
    stack.post("/sessions", status=201)
    with caplog.at_level("INFO", logger="gymcore.api"):
        headers = {"Authorization": f"Bearer {TOKEN}", "User-Agent": "Spotter/1 CFNetwork/3826"}
        stack.client.post("/sessions/current/exercise", json={"slug": "bench_press"}, headers=headers)
        stack.client.post("/sessions/current/exercise", json={"slug": "squat"},
                          headers={**headers, "X-Spotter-Via": "siri"})  # fmt: skip
    assert "exercise chosen: bench_press via app (Spotter/1 CFNetwork/3826)" in caplog.text
    assert "exercise chosen: squat via siri (Spotter/1 CFNetwork/3826)" in caplog.text


def test_ending_is_idempotent(stack):
    sid = stack.post("/sessions", status=201)["session"]["id"]
    first = stack.post("/sessions/current/end", {"reason": "dashboard"})
    again = stack.post("/sessions/current/end", {"reason": "app"})  # a double click, or the phone ending it too
    assert first["state"] == again["state"] == "idle" and again["ended_session"] == first["ended_session"]
    assert first["ended_session"]["id"] == sid and first["ended_session"]["ended_reason"] == "dashboard"
    stack.clock.t += 601
    stack.post("/sessions/current/end", status=409)


def test_history(stack):
    sid = stack.post("/sessions", status=201)["session"]["id"]
    stack.post("/sessions/current/end", {"reason": "dashboard"})
    listed = stack.get("/sessions?limit=5")
    assert [s["id"] for s in listed] == [sid] and listed[0]["ended_reason"] == "dashboard"
    assert stack.get(f"/sessions/{sid}")["blocks"] == []


def test_exercises(stack):
    exercises = stack.get("/exercises")
    assert [e["slug"] for e in exercises][:2] == ["squat", "deadlift"]
    assert {e["slug"] for e in exercises if e["per_side"]} == {"dumbbell_row", "curl"}
    assert "leg_press" not in {e["slug"] for e in exercises}  # history-only: imported, no picker offers it


def test_vision_events_endpoint(stack):
    refused = stack.post("/internal/vision/events", {"type": "rep", "t": 1.0}, status=400)
    assert "not a vision event" in refused["detail"]
    stack.event({"type": "dance", "t": 1.0})  # a type vision added since: accepted and ignored
    r = stack.client.post("/internal/vision/events", content=b"not json",
                          headers={"Authorization": f"Bearer {TOKEN}"})  # fmt: skip
    assert r.status_code == 400
    stack.event({"type": "camera", "t": T0, "camera": "front", "status": "no_frames", "message": ""})
    assert stack.state()["vision"]["cameras"]["front"]["status"] == "no_frames"
    stack.event(rep(T0 + 1))  # valid but no workout: accepted and ignored
    assert stack.state()["state"] == "idle"
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    stack.event(rep(T0 + 12), at=T0 + 12.05)
    clip = f"{stack.state()['session']['id']}/{stack.state()['sets'][0]['id']}"
    top = {**recording(clip, "top"), "file": f"{clip}/top.h264"}  # no such camera: a 400, not a 500 retried for good
    assert "camera" in stack.post("/internal/vision/events", top, status=400)["detail"]


def test_latency_starts_empty(stack):
    assert stack.get("/internal/latency") == {"n": 0, "p50_ms": None, "p95_ms": None, "max_ms": None}


APPLE = {"provider": "apple_health", "id": "6F1C2D3E-0000-4000-8000-0000000000AA"}


def test_a_sessions_health_workout_is_stored_once(stack):
    """The Watch saves the Health workout when the session ends, then sends its reference (spec 2026-12-03 §4)."""
    sid = stack.post("/sessions", status=201)["session"]["id"]
    stack.post("/sessions/current/end", {"reason": "watch"})
    assert stack.get(f"/sessions/{sid}")["health_workout"] is None
    assert stack.put(f"/sessions/{sid}/health-workout", APPLE) == {"id": sid, "health_workout": APPLE}
    assert stack.put(f"/sessions/{sid}/health-workout", APPLE) == {"id": sid, "health_workout": APPLE}  # a resend
    assert stack.get(f"/sessions/{sid}")["health_workout"] == APPLE
    for other in ({**APPLE, "id": "another"}, {**APPLE, "provider": "health_connect"}):
        assert "already" in stack.put(f"/sessions/{sid}/health-workout", other, status=409)["detail"]
    assert stack.get(f"/sessions/{sid}")["health_workout"] == APPLE


def test_core_knows_no_provider_list(stack):
    """A Wear OS client would send Health Connect's record id: any slug is a provider, any id is kept as given."""
    sid = stack.post("/sessions", status=201)["session"]["id"]
    workout = {"provider": "health_connect", "id": "0b7c3a5e-record/1"}
    assert stack.put(f"/sessions/{sid}/health-workout", workout)["health_workout"] == workout


def test_a_health_workout_for_an_unknown_session_is_404_and_a_bad_body_422(stack):
    stack.put(f"/sessions/{uuid.uuid4()}/health-workout", APPLE, status=404)
    sid = stack.post("/sessions", status=201)["session"]["id"]
    bad = [{}, {"provider": "apple_health"}, {"id": "x"}, {"provider": "Apple Health", "id": "x"},
           {"provider": "a" * 33, "id": "x"}, {"provider": "apple_health", "id": ""},
           {"provider": "apple_health", "id": "x" * 129}, {"provider": "9lives", "id": "x"},
           {"provider": "_health", "id": "x"}, {"provider": "apple_health", "id": "\x00"},
           {"provider": "apple_health", "id": " "}, {"provider": "apple_health", "id": "a\nb"}]  # fmt: skip
    for body in bad:
        stack.put(f"/sessions/{sid}/health-workout", body, status=422)


def test_closing_the_session_keeps_its_health_workout(stack):
    """Linked while the session is open (a Watch that ended it offline), then ended: SessionClosed updates only its
    own columns."""
    sid = stack.post("/sessions", status=201)["session"]["id"]
    stack.put(f"/sessions/{sid}/health-workout", APPLE)
    stack.post("/sessions/current/end", {"reason": "voice"})
    assert stack.get(f"/sessions/{sid}")["health_workout"] == APPLE


def test_the_longest_provider_and_id_are_accepted(stack):
    sid = stack.post("/sessions", status=201)["session"]["id"]
    workout = {"provider": "a" * 32, "id": "x" * 128}
    assert stack.put(f"/sessions/{sid}/health-workout", workout)["health_workout"] == workout
