"""Download the pose models once, before any stream process starts.

rtmlib downloads a model on first use and extracts every zip into the same `checkpoints/tmp/` directory, so two
processes that start on a cold cache race and one of them fails (docs/benchmarks/2026-11-m1-python-throughput.md,
2026-11-16 run 3). Fetching both models in the parent first means every worker finds them in the cache
($XDG_CACHE_HOME/rtmlib, /data/gym-app/cache on the box).
"""

from __future__ import annotations

from collections.abc import Callable


def model_urls(mode: str, modes: dict | None = None) -> list[str]:
    """[detector URL, pose URL] of an rtmlib BodyWithFeet mode ('lightweight', 'balanced', 'performance')."""
    if modes is None:
        from rtmlib import BodyWithFeet  # GPU image only

        modes = BodyWithFeet.MODE
    if mode not in modes:
        raise ValueError(f"unknown pose mode {mode!r}; expected one of {', '.join(sorted(modes))}")
    return [modes[mode]["det"], modes[mode]["pose"]]


def prefetch_models(
    mode: str = "balanced", download: Callable[[str], str] | None = None, modes: dict | None = None
) -> list[str]:
    """Download (or find in the cache) the detector and pose models for `mode`; returns their local paths."""
    if download is None:
        from rtmlib.tools.file import download_checkpoint as download  # GPU image only
    return [download(url) for url in model_urls(mode, modes)]
