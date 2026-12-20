import pytest

import gymvision.bench as bench
from gymvision.cli import main
from gymvision.models import model_urls, prefetch_models

MODES = {"balanced": {"det": "https://x/yolox_m.zip", "pose": "https://x/rtmpose_m.zip", "det_input_size": (640, 640)}}


def test_model_urls_are_detector_then_pose():
    assert model_urls("balanced", modes=MODES) == ["https://x/yolox_m.zip", "https://x/rtmpose_m.zip"]


def test_unknown_mode_is_rejected():
    with pytest.raises(ValueError, match="unknown pose mode 'huge'"):
        model_urls("huge", modes=MODES)


def test_prefetch_downloads_each_model_once_and_returns_the_paths():
    calls = []

    def download(url):
        calls.append(url)
        return "/cache/" + url.rsplit("/", 1)[1]

    paths = prefetch_models("balanced", download=download, modes=MODES)
    assert calls == ["https://x/yolox_m.zip", "https://x/rtmpose_m.zip"]
    assert paths == ["/cache/yolox_m.zip", "/cache/rtmpose_m.zip"]


def test_bench_prefetches_in_the_parent_before_starting_workers(monkeypatch):
    seen = []

    def fake_prefetch(mode):
        seen.append(mode)
        raise RuntimeError("stop before spawning")

    monkeypatch.setattr(bench, "prefetch_models", fake_prefetch)
    with pytest.raises(RuntimeError, match="stop before spawning"):
        bench.run_benchmark("clip.mp4", streams=2, mode="lightweight")
    assert seen == ["lightweight"]


def test_models_command_prints_the_paths(monkeypatch, capsys):
    monkeypatch.setattr("gymvision.models.prefetch_models", lambda mode: [f"/cache/{mode}-det", f"/cache/{mode}-pose"])
    assert main(["models", "--mode", "balanced"]) == 0
    assert capsys.readouterr().out.split() == ["/cache/balanced-det", "/cache/balanced-pose"]
