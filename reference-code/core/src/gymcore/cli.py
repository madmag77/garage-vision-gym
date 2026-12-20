"""gymcore serve [--migrate] | migrate | token | coaching set <slug> | coaching show [<slug>] |
import-hevy <workouts.csv> [<measurements.csv>] [--dry-run]"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import secrets
import sys

from gymcore.config import Settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gymcore", description="gym-app core server")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="run the API, WebSocket and dashboard server")
    serve.add_argument("--migrate", action="store_true", help="apply database migrations first")
    sub.add_parser("migrate", help="apply database migrations")
    sub.add_parser("token", help="print a new random API token for GYM_API_TOKEN")
    coaching = sub.add_parser("coaching", help="an exercise's cues and targets, straight from the database")
    action = coaching.add_subparsers(dest="action", required=True)
    put = action.add_parser("set", help="add a new version from JSON on stdin: {cues, targets, source?, note?}")
    put.add_argument("slug")
    show = action.add_parser("show", help="print the current versions as JSON (every exercise's, or one)")
    show.add_argument("slug", nargs="?")
    hevy = sub.add_parser("import-hevy", help="import Hevy's CSV exports once (Hevy import spec, 2026-12-10)")
    hevy.add_argument("workouts", help="workout_data.csv")
    hevy.add_argument("measurements", nargs="?", help="measurement_data.csv (body weight and fat)")
    hevy.add_argument("--dry-run", action="store_true", help="print what would be imported and write nothing")
    args = parser.parse_args(argv)

    if args.command == "token":
        print(secrets.token_urlsafe(32))
        return 0
    try:
        settings = Settings.from_env()
    except ValueError as exc:
        print(f"gymcore: {exc}", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.command == "coaching":
        return asyncio.run(_coaching(args, settings))
    if args.command == "import-hevy":
        return asyncio.run(_import_hevy(args, settings))
    if args.command == "migrate" or (args.command == "serve" and args.migrate):
        from gymcore.migrate import upgrade

        upgrade(settings.database_url)
    if args.command == "serve":
        import uvicorn

        from gymcore.app import create_app

        uvicorn.run(create_app(settings), host=settings.host, port=settings.port, access_log=False,
                    log_config=None, ws="websockets-sansio")  # fmt: skip
    return 0


async def _coaching(args: argparse.Namespace, settings: Settings) -> int:
    """`coaching set` validates stdin before touching the database and syncs the exercise catalogue first (as core
    does at startup), so it works on a database core has not run on yet. Runs in the core container
    (`docker compose exec -T core gymcore coaching …`): the API token never goes on a command line.

    Exit codes: 0 done; 1 `show <slug>` found no record; 2 bad input (unknown slug, invalid JSON or record, a target
    that is not one of the exercise's form checks or is out of its range, stdin that is not UTF-8); 3 the database is
    unavailable."""
    from pydantic import ValidationError
    from sqlalchemy.exc import SQLAlchemyError

    from gymcore import coaching_store, store
    from gymcore.coaching import CoachingIn, target_problems
    from gymcore.db import Database
    from gymcore.exercises import load_catalogue

    catalogue = load_catalogue(settings.exercises_file)
    if args.slug is not None and args.slug not in catalogue:
        print(f"gymcore: unknown exercise {args.slug!r}; known: {', '.join(catalogue)}", file=sys.stderr)
        return 2
    body = None
    if args.action == "set":
        try:
            body = CoachingIn.model_validate_json(sys.stdin.read())
        except (ValidationError, UnicodeDecodeError) as exc:
            print(f"gymcore: invalid coaching record: {exc}", file=sys.stderr)
            return 2
        if problem := target_problems(args.slug, catalogue[args.slug].checks, body.targets):
            print(f"gymcore: {problem}", file=sys.stderr)
            return 2
    db = Database(settings.database_url)
    try:
        if body is not None:
            await store.sync_exercises(db, catalogue)
            out = await coaching_store.put_coaching(db, args.slug, body)
        elif args.slug is None:
            out = await coaching_store.current_records(db)
        else:
            out = await coaching_store.current_record(db, args.slug)
            if out is None:
                print(f"gymcore: no coaching for {args.slug}", file=sys.stderr)
                return 1
    except (OSError, SQLAlchemyError) as exc:
        print(f"gymcore: database unavailable: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    finally:
        await db.dispose()
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())


async def _import_hevy(args: argparse.Namespace, settings: Settings) -> int:
    """Reads both files before touching the database; syncs the catalogue first (the history-only exercises the sets
    refer to), then prints the plan and, without --dry-run, writes it in one transaction. Runs in the core container
    after a fresh backup (deploy/README.md). Exit codes: 0 done; 2 a file that can't be imported (it says why);
    3 the database is unavailable."""
    from pathlib import Path

    from sqlalchemy.exc import SQLAlchemyError

    from gymcore import hevy, store
    from gymcore.db import Database
    from gymcore.exercises import load_catalogue

    catalogue = load_catalogue(settings.exercises_file)
    try:
        workouts = hevy.parse_workouts(Path(args.workouts).read_text(encoding="utf-8"))
        measurements = (hevy.parse_measurements(Path(args.measurements).read_text(encoding="utf-8"))
                        if args.measurements else [])  # fmt: skip
    except (OSError, UnicodeDecodeError, hevy.HevyFormatError) as exc:
        print(f"gymcore: {exc}", file=sys.stderr)
        return 2
    differing = hevy.pair_sides(workouts, {slug for slug, ex in catalogue.items() if ex.per_side})
    db = Database(settings.database_url)
    try:
        await store.sync_exercises(db, catalogue)
        plan = hevy.plan(workouts, await hevy.load_spotter_sessions(db))
        print(hevy.report(plan, measurements))
        if differing:
            print(f"{differing} one-arm pairs had different weights: the first set's is kept")
        if args.dry_run:
            print("dry run: nothing written")
            return 0
        added = await hevy.write(db, plan, measurements)
        print("written: " + ", ".join(f"{n} {what}" for what, n in added.items()))
        return 0
    except (OSError, SQLAlchemyError) as exc:
        print(f"gymcore: the database is unavailable: {exc}", file=sys.stderr)
        return 3
    finally:
        await db.dispose()
