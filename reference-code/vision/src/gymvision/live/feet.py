"""Feet that stay on the floor: an ankle one camera loses is taken where it was last seen well."""

from __future__ import annotations

from collections import deque

import numpy as np

from gymvision.keypoints import KP
from gymvision.signals import SIDES

SEEN_CONF = 0.5  # an ankle at least this confident is seen well. With dark shoes: 0.6-0.7 standing, 0.2-0.3 low
WINDOW_S = 3.0  # the place is the median of the sightings over this long, up to the last one
HOLD_S = 10.0  # a sighting older than this is not used: no rep takes as long (the squat's max_rep_seconds is 8)
WALKED_OFF = 0.6  # torso lengths between the hip and the foot's place, sideways: the lifter is no longer over it


class PlantedFeet:
    """One camera's ankles of a lifter whose feet do not move during a rep (ExerciseConfig.planted_feet).

    hold() returns the frame's keypoints with each ankle that is not seen well moved to where it was: the median of its
    confident sightings. An ankle seen well is never touched, so a clear picture is counted as before. Nothing is held
    before the first sighting, HOLD_S after the last one, or when the hip is no longer over the foot (the lifter walked
    away)."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._seen: dict[str, deque[tuple[float, float, float]]] = {side: deque() for side in SIDES}

    def hold(self, t: float, kps: np.ndarray | None) -> np.ndarray | None:
        if kps is None:
            return None
        out = kps
        for side in SIDES:
            ankle, seen = kps[KP[f"{side}_ankle"]], self._seen[side]
            if np.isfinite(ankle).all() and ankle[2] >= SEEN_CONF:
                seen.append((t, float(ankle[0]), float(ankle[1])))
                while t - seen[0][0] > WINDOW_S:
                    seen.popleft()
            elif seen and t - seen[-1][0] <= HOLD_S:
                x, y = np.median(np.array(seen)[:, 1:], axis=0)
                hip, shoulder = kps[KP[f"{side}_hip"], :2], kps[KP[f"{side}_shoulder"], :2]
                if abs(hip[0] - x) <= WALKED_OFF * np.linalg.norm(shoulder - hip):  # False for NaN: nobody to judge by
                    if out is kps:
                        out = kps.copy()
                    out[KP[f"{side}_ankle"]] = x, y, SEEN_CONF
        return out
