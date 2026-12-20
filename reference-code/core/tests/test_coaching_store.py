"""The coaching table (form-feedback spec §3): append-only, the newest row per exercise is current."""

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import insert
from sqlalchemy.exc import IntegrityError

from gymcore.coaching import Coaching, CoachingIn
from gymcore.coaching_store import coaching_history, current_record, current_records, load_coaching, put_coaching
from gymcore.db import Database
from gymcore.models import CoachingRow
from gymcore.store import sync_exercises

from fakes import CATALOGUE, COACHING_SEED

pytestmark = pytest.mark.db


def _body(data: dict) -> CoachingIn:
    return CoachingIn.model_validate(data)


async def test_a_record_is_stored_and_read_back(db_url):
    db = Database(db_url)
    try:
        await sync_exercises(db, CATALOGUE)
        assert await current_record(db, "dumbbell_row") is None and await load_coaching(db, "dumbbell_row") is None
        record = await put_coaching(db, "dumbbell_row", _body(COACHING_SEED))
        assert record["cues"] == COACHING_SEED["cues"] and record["source"] == "manual"
        assert record["targets"] == {"lowering": 1.5, "twist": 6.0}
        assert record["note"] == COACHING_SEED["note"] and record["updated_at"].endswith("Z")
        assert await current_record(db, "dumbbell_row") == record
        assert await load_coaching(db, "dumbbell_row") == Coaching(
            tuple(COACHING_SEED["cues"]), {"lowering": 1.5, "twist": 6.0}
        )
    finally:
        await db.dispose()


async def test_the_newest_version_is_current_and_the_history_is_newest_first(db_url):
    db = Database(db_url)
    try:
        await sync_exercises(db, CATALOGUE)
        first = await put_coaching(db, "dumbbell_row", _body(COACHING_SEED))
        second = await put_coaching(db, "dumbbell_row", _body({"cues": ["Elbow to your back pocket"], "targets": {},
                                                               "source": "analysis"}))  # fmt: skip
        squat = await put_coaching(db, "squat", _body({"cues": ["Chest up"], "targets": {}}))
        assert await current_record(db, "dumbbell_row") == second
        assert await current_records(db) == {"dumbbell_row": second, "squat": squat}
        assert await coaching_history(db, "dumbbell_row") == [second, first]
        assert await coaching_history(db, "curl") == []
        assert await load_coaching(db, "dumbbell_row") == Coaching(("Elbow to your back pocket",), {})
        assert await load_coaching(db, "squat") == Coaching(("Chest up",), {})
    finally:
        await db.dispose()


async def test_an_empty_version_clears_the_exercises_coaching(db_url):
    db = Database(db_url)
    try:
        await sync_exercises(db, CATALOGUE)
        await put_coaching(db, "dumbbell_row", _body(COACHING_SEED))
        empty = await put_coaching(db, "dumbbell_row", _body({"cues": [], "targets": {}}))
        assert await current_record(db, "dumbbell_row") == empty  # kept as a version
        assert await load_coaching(db, "dumbbell_row") is None  # but the workout has none
    finally:
        await db.dispose()


async def test_the_table_refuses_an_unknown_source_or_exercise(db_url):
    db = Database(db_url)
    try:
        await sync_exercises(db, CATALOGUE)
        for values in ({"exercise_slug": "squat", "source": "ai"}, {"exercise_slug": "zumba", "source": "manual"}):
            with pytest.raises(IntegrityError):
                async with db.sessions() as s, s.begin():
                    await s.execute(insert(CoachingRow).values(id=uuid.uuid4(), cues=[], targets={}, **values))
    finally:
        await db.dispose()


async def test_versions_written_in_the_same_instant_are_ordered_by_seq(db_url):
    db = Database(db_url)
    try:
        await sync_exercises(db, CATALOGUE)
        stamp = datetime(2027, 1, 1, tzinfo=UTC)
        async with db.sessions() as s, s.begin():
            for note in ("a", "b", "c"):
                row = dict(id=uuid.uuid4(), exercise_slug="squat", cues=[], targets={}, source="manual")
                await s.execute(insert(CoachingRow).values(note=note, created_at=stamp, **row))
        assert [r["note"] for r in await coaching_history(db, "squat")] == ["c", "b", "a"]
        assert (await current_record(db, "squat"))["note"] == "c"
        assert (await current_records(db))["squat"]["note"] == "c"
    finally:
        await db.dispose()
