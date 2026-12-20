import asyncio
import uuid
from datetime import UTC, datetime

import asyncpg
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import insert, text
from sqlalchemy.exc import IntegrityError

from gymcore.db import Database
from gymcore.migrate import downgrade, upgrade
from gymcore.models import Base, SessionRow

from pg import create_database, drop_database, plain

pytestmark = pytest.mark.db


async def test_the_migrations_build_exactly_the_models_schema(db_url):
    db = Database(db_url)
    try:
        async with db.engine.connect() as conn:
            diff = await conn.run_sync(lambda c: compare_metadata(MigrationContext.configure(c), Base.metadata))
    finally:
        await db.dispose()
    assert diff == []


async def test_only_one_session_can_be_open(db_url):
    db = Database(db_url)
    now = datetime.now(UTC)
    try:
        async with db.sessions() as s, s.begin():
            await s.execute(insert(SessionRow).values(id=uuid.uuid4(), started_at=now, status="open"))
        with pytest.raises(IntegrityError):
            async with db.sessions() as s, s.begin():
                await s.execute(insert(SessionRow).values(id=uuid.uuid4(), started_at=now, status="open"))
    finally:
        await db.dispose()


async def test_the_last_session_lookup_by_exercise_has_an_index(db_url):
    db = Database(db_url)
    try:
        async with db.engine.connect() as conn:
            rows = await conn.execute(text("SELECT indexdef FROM pg_indexes WHERE tablename = 'exercise_blocks'"))
            defs = [r[0] for r in rows]
    finally:
        await db.dispose()
    assert any("(exercise_slug)" in d for d in defs), defs


async def test_the_current_coaching_lookup_has_an_index(db_url):
    db = Database(db_url)
    try:
        async with db.engine.connect() as conn:
            rows = await conn.execute(text("SELECT indexdef FROM pg_indexes WHERE tablename = 'coaching'"))
            defs = [r[0] for r in rows]
    finally:
        await db.dispose()
    assert any("(exercise_slug, created_at, seq)" in d for d in defs), defs


async def test_an_exercise_may_be_counted_from_both_arms(db_url):
    db = Database(db_url)
    row = {"slug": "x_both", "name": "X", "category": "barbell", "views": "side_only", "counter_config": "{}"}
    try:
        async with db.sessions() as s, s.begin():
            sql = ("INSERT INTO exercises (slug, name, category, views, sides, counter_config) "
                   "VALUES (:slug, :name, :category, :views, 'both', CAST(:counter_config AS jsonb))")  # fmt: skip
            await s.execute(text(sql), row)
        with pytest.raises(IntegrityError):
            async with db.sessions() as s, s.begin():
                await s.execute(text("UPDATE exercises SET sides = 'all' WHERE slug = 'x_both'"))
        async with db.sessions() as s, s.begin():
            await s.execute(text("DELETE FROM exercises WHERE slug = 'x_both'"))
    finally:
        await db.dispose()


async def test_a_health_workout_needs_both_its_provider_and_its_id(db_url):
    db = Database(db_url)
    now = datetime.now(UTC)
    try:
        for half in ({"health_provider": "apple_health"}, {"health_workout_id": "x"}):
            with pytest.raises(IntegrityError):
                async with db.sessions() as s, s.begin():
                    await s.execute(insert(SessionRow).values(id=uuid.uuid4(), started_at=now, status="ended", **half))
    finally:
        await db.dispose()


async def _sql(url: str, sql: str, *args):
    conn = await asyncpg.connect(plain(url))
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


def test_a_healthkit_uuid_stored_before_0004_becomes_an_apple_health_workout(pg_server):
    """Nothing wrote the old column, but the migration keeps whatever is there, both ways."""
    url = create_database(pg_server.admin_url)
    sid, hk = uuid.uuid4(), uuid.uuid4()
    try:
        upgrade(url, "0003")
        insert_sql = "INSERT INTO sessions (id, started_at, status, healthkit_uuid) VALUES ($1, now(), 'ended', $2)"
        asyncio.run(_sql(url, insert_sql, sid, hk))
        upgrade(url)
        rows = asyncio.run(_sql(url, "SELECT health_provider, health_workout_id FROM sessions"))
        assert [tuple(r) for r in rows] == [("apple_health", str(hk))]
        new_sql = (
            "INSERT INTO sessions (id, started_at, status, health_provider, health_workout_id) "
            "VALUES ($1, now(), 'ended', $2, $3)"
        )
        asyncio.run(_sql(url, new_sql, uuid.uuid4(), "health_connect", str(uuid.uuid4())))
        asyncio.run(_sql(url, new_sql, uuid.uuid4(), "apple_health", "not-a-uuid"))
        downgrade(url, "0003")  # lossy, and never fails: only apple_health UUIDs survive
        kept = [r[0] for r in asyncio.run(_sql(url, "SELECT healthkit_uuid FROM sessions"))]
        assert sorted(kept, key=lambda x: x is None) == [hk, None, None]
    finally:
        drop_database(pg_server.admin_url, url)


async def test_a_manual_exercise_has_no_views_and_a_measure(db_url):
    db = Database(db_url)
    try:
        async with db.engine.begin() as conn:
            await conn.execute(text(
                "INSERT INTO exercises (slug, name, category, views, sides, counter_config, measure) "
                "VALUES ('walk', 'Walk', 'bodyweight', NULL, 'either', '{}'::jsonb, 'distance')"
            ))  # fmt: skip
            walk = await conn.execute(text("SELECT measure FROM exercises WHERE slug = 'walk'"))
            assert walk.scalar() == "distance"
        with pytest.raises(IntegrityError):
            async with db.engine.begin() as conn:
                await conn.execute(text(
                    "INSERT INTO exercises (slug, name, category, views, sides, counter_config, measure) "
                    "VALUES ('bad', 'Bad', 'bodyweight', NULL, 'either', '{}'::jsonb, 'kg')"
                ))  # fmt: skip
        async with db.engine.begin() as conn:  # an exercise stored before 0005 measures reps
            await conn.execute(text(
                "INSERT INTO exercises (slug, name, category, views, sides, counter_config) "
                "VALUES ('old', 'Old', 'barbell', '3d', 'either', '{}'::jsonb)"
            ))  # fmt: skip
            assert (await conn.execute(text("SELECT measure FROM exercises WHERE slug = 'old'"))).scalar() == "reps"
    finally:
        await db.dispose()


def test_0006_adds_each_sets_heart_rate_and_takes_it_away_again(pg_server):
    url = create_database(pg_server.admin_url)
    sid, bid, set_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    hr = (
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'sets' "
        "AND column_name IN ('hr_start', 'hr_avg', 'hr_max')"
    )
    try:
        upgrade(url, "0005")
        asyncio.run(_sql(url, "INSERT INTO exercises (slug, name, category, views, sides, counter_config) "
                              "VALUES ('squat', 'Squat', 'barbell', '3d', 'either', '{}'::jsonb)"))  # fmt: skip
        asyncio.run(_sql(url, "INSERT INTO sessions (id, started_at, status) VALUES ($1, now(), 'ended')", sid))
        asyncio.run(_sql(url, "INSERT INTO exercise_blocks (id, session_id, exercise_slug, position, started_at) "
                              "VALUES ($1, $2, 'squat', 1, now())", bid, sid))  # fmt: skip
        asyncio.run(_sql(url, "INSERT INTO sets (id, block_id, position, weight_source, reps, partial_reps, "
                              "started_at) VALUES ($1, $2, 1, 'auto', 5, 0, now())", set_id, bid))  # fmt: skip
        upgrade(url)
        rows = asyncio.run(_sql(url, "SELECT hr_start, hr_avg, hr_max FROM sets"))
        assert [tuple(r) for r in rows] == [(None, None, None)]  # a set stored before 0006 has none
        asyncio.run(_sql(url, "UPDATE sets SET hr_start = 96, hr_avg = 128, hr_max = 151"))
        downgrade(url, "0005")
        assert asyncio.run(_sql(url, hr)) == []
        assert [r[0] for r in asyncio.run(_sql(url, "SELECT reps FROM sets"))] == [5]  # the set itself stays
    finally:
        drop_database(pg_server.admin_url, url)


def test_0007_adds_a_sessions_source_and_title_and_the_import_weight_source(pg_server):
    url = create_database(pg_server.admin_url)
    sid, bid = uuid.uuid4(), uuid.uuid4()
    try:
        upgrade(url, "0006")
        asyncio.run(_sql(url, "INSERT INTO exercises (slug, name, category, views, sides, counter_config) "
                              "VALUES ('squat', 'Squat', 'barbell', '3d', 'either', '{}'::jsonb)"))  # fmt: skip
        asyncio.run(_sql(url, "INSERT INTO sessions (id, started_at, status) VALUES ($1, now(), 'ended')", sid))
        upgrade(url)
        rows = asyncio.run(_sql(url, "SELECT source, title FROM sessions"))
        assert [tuple(r) for r in rows] == [("spotter", None)]  # every session before 0007 is core's own
        asyncio.run(_sql(url, "INSERT INTO exercise_blocks (id, session_id, exercise_slug, position, started_at) "
                              "VALUES ($1, $2, 'squat', 1, now())", bid, sid))  # fmt: skip
        asyncio.run(_sql(url, "INSERT INTO sets (id, block_id, position, weight_source, reps, partial_reps, "
                              "started_at) VALUES ($1, $2, 1, 'import', 5, 0, now())", uuid.uuid4(), bid))  # fmt: skip
        with pytest.raises(asyncpg.CheckViolationError):
            asyncio.run(_sql(url, "UPDATE sessions SET source = 'strong'"))
        asyncio.run(_sql(url, "INSERT INTO body_measurements (measured_at, weight_kg, source) "
                              "VALUES (now(), 70.1, 'hevy')"))  # fmt: skip
        downgrade(url, "0006")
        assert asyncio.run(_sql(url, "SELECT reps FROM sets")) == []  # imported sets go with the import
        assert len(asyncio.run(_sql(url, "SELECT id FROM sessions"))) == 1  # core's own session stays
    finally:
        drop_database(pg_server.admin_url, url)
