"""Weight auto-fill (spec §4)."""

from __future__ import annotations

from collections.abc import Sequence


def next_weight(
    last_session: Sequence[float | None], today: Sequence[float | None], given: float | None = None
) -> float | None:
    """The weight for the next set of an exercise.

    last_session: that exercise's set weights last time, in order. today: its set weights so far today. given: the
    weight last given today for this exercise (any source but auto), if any: it stays for every later
    set until another is given. Until then, set n gets last session's set n; beyond last session's count, its last
    weight; an unknown (None) weight falls back to the nearest earlier known one. With no history at all, today's
    previous set is repeated."""
    if given is not None:
        return given
    n = len(today) + 1
    for weight in reversed(last_session[: min(n, len(last_session))]):
        if weight is not None:
            return weight
    for weight in reversed(today):
        if weight is not None:
            return weight
    return None
