import uuid
from datetime import UTC, datetime

import pytest

from gymcore.db import Database
from gymcore.effects import (
    BlockClosed,
    BlockOpened,
    RecordingSaved,
    RepAdded,
    SessionClosed,
    SessionOpened,
    SetClosed,
    SetOpened,
)
from gymcore.history import list_sessions, session_detail
from gymcore.store import apply, sync_exercises

from fakes import CATALOGUE, T0

pytestmark = pytest.mark.db
U = uuid.UUID


async def _workout(db, sid=U(int=1), t0=T0, close=True):
    b1, b2, s1, s2 = U(int=sid.int + 10), U(int=sid.int + 11), U(int=sid.int + 20), U(int=sid.int + 21)
    fx = [
        SessionOpened(sid, t0), BlockOpened(b1, sid, "squat", 1, t0 + 1),
        SetOpened(s1, b1, 1, 100.0, "auto", t0 + 10),
        RepAdded(U(int=sid.int + 30), s1, 1, t0 + 10, t0 + 11, t0 + 12, False, "right", "3d", 1, 0, None),
        SetClosed(s1, t0 + 12, 1, 0, None),
        RecordingSaved(s1, "side", f"{sid}/{s1}/side.h264", t0 + 5, t0 + 14), BlockClosed(b1, t0 + 30),
        BlockOpened(b2, sid, "curl", 2, t0 + 30), SetOpened(s2, b2, 1, 12.0, "auto", t0 + 40),
        RepAdded(U(int=sid.int + 31), s2, 1, t0 + 40, t0 + 41, t0 + 42, False, "left", "3d", 1, 0,
                 {"left": 1, "right": 0}),
    ]  # fmt: skip
    if close:
        fx += [
            SetClosed(s2, t0 + 42, 1, 0, {"left": 1, "right": 0}),
            BlockClosed(b2, t0 + 60),
            SessionClosed(sid, t0 + 60, "dashboard", t0 + 60),
        ]
    await apply(db, fx)
    return b1, b2, s1, s2


@pytest.fixture
async def db(db_url):
    database = Database(db_url)
    await sync_exercises(database, CATALOGUE)
    yield database
    await database.dispose()


async def test_list_sessions_newest_first(db):
    await _workout(db, U(int=1), T0 - 86400)
    await _workout(db, U(int=100), T0, close=False)
    listed = await list_sessions(db, limit=10)
    assert [x["id"] for x in listed] == [str(U(int=100)), str(U(int=1))]
    assert listed[1] == {
        "id": str(U(int=1)), "started_at": "2027-01-14T08:00:00.000Z", "ended_at": "2027-01-14T08:01:00.000Z",
        "status": "ended", "ended_reason": "dashboard", "exercises": ["squat", "curl"], "sets": 2,
    }  # fmt: skip
    before = datetime.fromtimestamp(T0 - 1, UTC)
    assert [x["id"] for x in await list_sessions(db, limit=10, before=before)] == [str(U(int=1))]


async def test_session_detail_nests_blocks_sets_reps_and_recordings(db):
    b1, b2, s1, s2 = await _workout(db)
    d = await session_detail(db, U(int=1))
    assert [b["exercise_slug"] for b in d["blocks"]] == ["squat", "curl"]
    assert d["blocks"][1]["exercise_name"] == "Curl" and d["blocks"][1]["per_side"] is True
    squat_set = d["blocks"][0]["sets"][0]
    assert squat_set["id"] == str(s1) and squat_set["weight_kg"] == 100.0 and squat_set["reps"] == 1
    assert squat_set["rep_details"] == [{"position": 1, "t_start": "2027-01-15T08:00:10.000Z",
                                         "t_far": "2027-01-15T08:00:11.000Z", "t_end": "2027-01-15T08:00:12.000Z",
                                         "side": "right", "partial": False}]  # fmt: skip
    assert squat_set["recordings"][0]["camera"] == "side" and squat_set["recordings"][0]["path"].endswith("side.h264")
    assert d["blocks"][1]["sets"][0]["reps_by_side"] == {"left": 1, "right": 0}
    assert await session_detail(db, U(int=12345)) is None


async def test_a_clips_parts_are_listed_in_order(db):
    """Vision restarted mid-set: the set's clip has a part 2 (and the side camera's part 2 arrived first)."""
    sid = U(int=1)
    _, _, s1, _ = await _workout(db, sid)
    await apply(db, [
        RecordingSaved(s1, "side", f"{sid}/{s1}/side-p2.h264", T0 + 20, T0 + 30, 2),
        RecordingSaved(s1, "front", f"{sid}/{s1}/front-p2.h264", T0 + 20, T0 + 30, 2),
        RecordingSaved(s1, "front", f"{sid}/{s1}/front.h264", T0 + 5, T0 + 14),
        RecordingSaved(s1, "side", f"{sid}/{s1}/side-p2.h264", T0 + 20, T0 + 31, 2),  # sent again: replaces it
    ])  # fmt: skip
    recs = (await session_detail(db, sid))["blocks"][0]["sets"][0]["recordings"]
    assert [(r["camera"], r["part"], r["path"].rsplit("/", 1)[1]) for r in recs] == [
        ("front", 1, "front.h264"), ("front", 2, "front-p2.h264"),
        ("side", 1, "side.h264"), ("side", 2, "side-p2.h264"),
    ]  # fmt: skip
    assert recs[3]["t_end"] == "2027-01-15T08:00:31.000Z"


async def test_the_detail_says_what_each_set_measures(db):
    sid, bid, set_id = U(int=500), U(int=501), U(int=502)
    await apply(db, [
        SessionOpened(sid, T0), BlockOpened(bid, sid, "side_plank", 1, T0 + 1),
        SetOpened(set_id, bid, 1, None, "auto", T0 + 10), SetClosed(set_id, T0 + 55, 0, 0, None, duration_s=45.0),
    ])  # fmt: skip
    (block,) = (await session_detail(db, sid))["blocks"]
    assert block["measure"] == "time" and block["manual"] is True
    (s,) = block["sets"]
    assert s["duration_s"] == 45.0 and s["distance_m"] is None


async def test_the_detail_carries_each_sets_heart_rate(db):
    sid, bid, s1, s2 = U(int=600), U(int=601), U(int=602), U(int=603)
    await apply(db, [
        SessionOpened(sid, T0), BlockOpened(bid, sid, "squat", 1, T0 + 1),
        SetOpened(s1, bid, 1, 100.0, "auto", T0 + 10),
        SetClosed(s1, T0 + 40, 5, 0, None, hr_start=96, hr_avg=131, hr_max=152),
        SetOpened(s2, bid, 2, 100.0, "auto", T0 + 100), SetClosed(s2, T0 + 130, 5, 0, None),
    ])  # fmt: skip
    sets = (await session_detail(db, sid))["blocks"][0]["sets"]
    assert [(x["hr_start"], x["hr_avg"], x["hr_max"]) for x in sets] == [(96, 131, 152), (None, None, None)]
