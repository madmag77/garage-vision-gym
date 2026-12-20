"""Each exercise's muscles and how-to steps (exercise_guides.json, written by tools/free_exercise_db.py from Free
Exercise DB; spec 2026-12-20-muscle-sets-design.md)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

FILE = Path(__file__).with_name("exercise_guides.json")


@dataclass(frozen=True)
class Guide:
    primary: tuple[str, ...] = ()  # the main muscles; none: its sets are not counted (cardio, warm-ups)
    secondary: tuple[str, ...] = ()  # the helping ones
    steps: tuple[str, ...] = ()


def load(path: Path = FILE) -> dict[str, Guide]:
    entries = json.loads(path.read_text(encoding="utf-8"))["exercises"]
    return {k: Guide(tuple(e["primary"]), tuple(e["secondary"]), tuple(e["guide"])) for k, e in entries.items()}


GUIDES = load()


def guide(slug: str) -> Guide:
    return GUIDES.get(slug, Guide())
