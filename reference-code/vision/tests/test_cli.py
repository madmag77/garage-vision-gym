import sys
import time

import cv2
import numpy as np
import pytest

import gymvision.bench as bench
from gymvision.bench import StreamStats
from gymvision.cli import main

from synthetic import rep_profile, sequence_for_signal


def _fixture(path, n_reps=5):
    t, v = rep_profile(n_reps, rest=175, far=75)
    sequence_for_signal("knee_angle", t, v).save(path)
    return path


def test_count(tmp_path, capsys):
    fixture = _fixture(tmp_path / "squat-01.json")
    assert main(["count", str(fixture), "--exercise", "squat"]) == 0
    out = capsys.readouterr().out
    assert "squat: 5 reps (0 partial)" in out
    assert "rep 1:" in out


def test_count_unknown_exercise(tmp_path, capsys):
    fixture = _fixture(tmp_path / "squat-01.json")
    assert main(["count", str(fixture), "--exercise", "jumping_jack"]) == 2
    assert "unknown exercise" in capsys.readouterr().err


def test_golden_pass_and_fail(tmp_path, capsys):
    _fixture(tmp_path / "squat-01.json")
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text("sets:\n  - {fixture: squat-01.json, exercise: squat, reps: 5}\n")
    assert main(["golden", "--manifest", str(manifest)]) == 0
    assert "PASS" in capsys.readouterr().out
    manifest.write_text("sets:\n  - {fixture: squat-01.json, exercise: squat, reps: 4}\n")
    assert main(["golden", "--manifest", str(manifest)]) == 1
    assert "FAIL" in capsys.readouterr().out


def test_golden_empty_manifest_says_so_and_fails(tmp_path, capsys):
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text("sets: []\n")
    assert main(["golden", "--manifest", str(manifest)]) == 1
    out = capsys.readouterr().out
    assert "no sets in manifest" in out
    assert "%" not in out


def test_golden_shows_n_a_for_a_category_without_sets(tmp_path, capsys):
    _fixture(tmp_path / "squat-01.json")
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text("sets:\n  - {fixture: squat-01.json, exercise: squat, reps: 5}\n")
    assert main(["golden", "--manifest", str(manifest)]) == 0
    assert "dumbbell accuracy n/a" in capsys.readouterr().out


def _video(path, n=6, size=(64, 48), fps=30.0):
    w, h = size
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (w, h))
    for _ in range(n):
        writer.write(np.zeros((h, w, 3), np.uint8))
    writer.release()
    return path


def _stats(stream=0, fps=30.0, p95_ms=40.0, providers=None):
    return StreamStats(stream, int(fps * 30), 30.0, fps, 20.0, p95_ms, 0, providers=providers or {})


def test_bench_line_shows_active_providers(tmp_path, monkeypatch, capsys):
    providers = {"det": ["CUDAExecutionProvider", "CPUExecutionProvider"], "pose": ["CPUExecutionProvider"]}
    monkeypatch.setattr(bench, "run_benchmark", lambda *a, **k: [_stats(providers=providers)])
    assert main(["bench", str(_video(tmp_path / "clip.avi")), "--streams", "1"]) == 0
    out = capsys.readouterr().out
    assert "det=CUDA,CPU" in out
    assert "pose=CPU" in out


def test_bench_paces_and_gates_at_the_requested_fps(tmp_path, monkeypatch, capsys):
    calls = []

    def fake_run(*args, **kwargs):
        calls.append(kwargs)
        return [_stats(0, fps=24.0), _stats(1, fps=29.9)]

    monkeypatch.setattr(bench, "run_benchmark", fake_run)
    video = _video(tmp_path / "clip.avi", size=(64, 48), fps=24.0)
    assert main(["bench", str(video), "--fps", "24", "--max-side", "32", "--rotate", "90"]) == 0
    assert calls[0]["fps"] == 24.0 and calls[0]["max_side"] == 32 and calls[0]["rotate"] == 90
    out = capsys.readouterr().out
    assert "source 64x48 @ 24.0 fps -> processing 24x32 @ 24.0 fps" in out
    assert out.count("OK") == 2


def test_unexpected_error_exits_2_with_a_message(tmp_path, capsys):
    assert main(["count", str(tmp_path / "missing.json"), "--exercise", "squat"]) == 2
    err = capsys.readouterr().err
    assert "missing.json" in err
    assert "Traceback" not in err


def test_bench_stream_failure_exits_2(tmp_path, monkeypatch, capsys):
    def boom(*args, **kwargs):
        raise RuntimeError("benchmark stream failed:\n--- stream 0:\nTraceback ...\nValueError: bad model")

    monkeypatch.setattr(bench, "run_benchmark", boom)
    assert main(["bench", str(_video(tmp_path / "clip.avi"))]) == 2
    assert "ValueError: bad model" in capsys.readouterr().err


def test_missing_gpu_dependency_is_explained(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "rtmlib", None)  # as on a machine without the GPU image
    out = tmp_path / "out.json"
    assert main(["extract", str(_video(tmp_path / "clip.avi")), "-o", str(out)]) == 2
    err = capsys.readouterr().err
    assert "rtmlib" in err
    assert "run this inside the GPU image" in err


def test_missing_gpu_dependency_inside_a_bench_worker_is_explained(tmp_path, monkeypatch, capsys):
    def boom(*args, **kwargs):
        raise RuntimeError(
            "benchmark stream failed:\n--- stream 0:\nModuleNotFoundError: No module named 'onnxruntime'"
        )

    monkeypatch.setattr(bench, "run_benchmark", boom)
    assert main(["bench", str(_video(tmp_path / "clip.avi"))]) == 2
    assert "run this inside the GPU image" in capsys.readouterr().err


def test_a_broken_library_inside_an_installed_gpu_package_is_shown(tmp_path, monkeypatch, capsys):
    import gymvision.pose as pose

    def broken(*args, **kwargs):
        raise ImportError(
            "libcublasLt.so.12: cannot open shared object file: No such file or directory",
            name="onnxruntime.capi.onnxruntime_pybind11_state",
        )

    monkeypatch.setattr(pose, "RtmlibEstimator", broken)
    assert main(["extract", str(_video(tmp_path / "clip.avi")), "-o", str(tmp_path / "out.json")]) == 2
    err = capsys.readouterr().err
    assert "onnxruntime" in err
    assert "libcublasLt.so.12: cannot open shared object file" in err


class _NoModel:
    built = False

    def __init__(self, *args, **kwargs):
        _NoModel.built = True
        raise AssertionError("the model must not be built")


def test_extract_creates_the_output_directory_first(tmp_path, monkeypatch, capsys):
    import gymvision.pose as pose

    monkeypatch.setattr(pose, "RtmlibEstimator", _NoModel)
    out = tmp_path / "new" / "dir" / "out.json"
    main(["extract", str(_video(tmp_path / "clip.avi")), "-o", str(out)])
    assert out.parent.is_dir()


def test_extract_checks_the_output_directory_before_the_model(tmp_path, monkeypatch, capsys):
    import gymvision.pose as pose

    monkeypatch.setattr(pose, "RtmlibEstimator", _NoModel)
    _NoModel.built = False
    blocker = tmp_path / "file"
    blocker.write_text("not a directory")
    assert main(["extract", str(_video(tmp_path / "clip.avi")), "-o", str(blocker / "out.json")]) == 2
    assert not _NoModel.built
    assert "file" in capsys.readouterr().err


@pytest.mark.parametrize(
    "extra",
    [["--streams", "0"], ["--streams", "-1"], ["--seconds", "0"], ["--seconds", "-2"], ["--fps", "0"]],
)
def test_bench_rejects_bad_numbers(tmp_path, monkeypatch, capsys, extra):
    monkeypatch.setattr(bench, "run_benchmark", lambda *a, **k: pytest.fail("must not run"))
    with pytest.raises(SystemExit) as exc:
        main(["bench", str(tmp_path / "clip.avi"), *extra])
    assert exc.value.code == 2


def test_bench_default_gate_is_30_fps_at_1920(tmp_path, monkeypatch, capsys):
    calls = []

    def fake_run(*args, **kwargs):
        calls.append(kwargs)
        return [_stats(0, fps=24.0)]  # would pass at the 24 fps source rate, misses 30

    monkeypatch.setattr(bench, "run_benchmark", fake_run)
    assert main(["bench", str(_video(tmp_path / "clip.avi", fps=24.0))]) == 1
    assert calls[0]["fps"] == 30.0 and calls[0]["max_side"] == 1920
    assert "MISS" in capsys.readouterr().out


def test_bench_reports_vram_when_nvidia_smi_is_there(tmp_path, monkeypatch, capsys):
    samples = iter([1000, 4500])
    monkeypatch.setattr(bench, "query_vram_mb", lambda: next(samples, 1000))
    monkeypatch.setattr(bench, "run_benchmark", lambda *a, **k: (time.sleep(0.2), [_stats()])[1])
    monkeypatch.setattr(bench, "VRAM_POLL_SECONDS", 0.01)
    assert main(["bench", str(_video(tmp_path / "clip.avi"))]) == 0
    captured = capsys.readouterr()
    assert "+3500 MiB" in captured.out
    assert "budget" in captured.err


def test_bench_skips_vram_without_nvidia_smi(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bench, "query_vram_mb", lambda: None)
    monkeypatch.setattr(bench, "run_benchmark", lambda *a, **k: [_stats()])
    assert main(["bench", str(_video(tmp_path / "clip.avi"))]) == 0
    captured = capsys.readouterr()
    assert "VRAM" not in captured.out + captured.err


class _RecordingEstimator:
    calls: list[dict] = []

    def __init__(self, **kwargs):
        _RecordingEstimator.calls.append(kwargs)

    def __call__(self, frame):
        return np.zeros((0, 26, 2)), np.zeros((0, 26))


def test_extract_passes_det_every_and_records_it(tmp_path, monkeypatch, capsys):
    import gymvision.pose as pose
    from gymvision.keypoints import KeypointSequence

    monkeypatch.setattr(pose, "RtmlibEstimator", _RecordingEstimator)
    _RecordingEstimator.calls = []
    out = tmp_path / "out.json"
    video = _video(tmp_path / "clip.avi")
    assert main(["extract", str(video), "-o", str(out), "--det-every", "3", "--device", "cpu"]) == 0
    assert _RecordingEstimator.calls == [{"mode": "balanced", "device": "cpu", "det_every": 3}]
    assert KeypointSequence.load(out).meta == {"mode": "balanced", "det_every": 3}


def test_extract_det_every_defaults_to_one(tmp_path, monkeypatch, capsys):
    import gymvision.pose as pose

    monkeypatch.setattr(pose, "RtmlibEstimator", _RecordingEstimator)
    _RecordingEstimator.calls = []
    assert main(["extract", str(_video(tmp_path / "clip.avi")), "-o", str(tmp_path / "o.json")]) == 0
    assert _RecordingEstimator.calls[0]["det_every"] == 1


def test_bench_passes_det_every_and_shows_it(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(bench, "run_benchmark", lambda *a, **k: calls.append(k) or [_stats()])
    video = _video(tmp_path / "clip.avi")
    assert main(["bench", str(video), "--det-every", "4", "--mode", "lightweight"]) == 0
    assert calls[0]["det_every"] == 4 and calls[0]["mode"] == "lightweight"
    assert "mode lightweight, detector every 4 frames" in capsys.readouterr().out


def test_bench_det_every_defaults_to_one(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(bench, "run_benchmark", lambda *a, **k: calls.append(k) or [_stats()])
    assert main(["bench", str(_video(tmp_path / "clip.avi"))]) == 0
    assert calls[0]["det_every"] == 1
    assert "mode balanced, detector every frame" in capsys.readouterr().out


@pytest.mark.parametrize("command", ["extract", "bench"])
@pytest.mark.parametrize("bad", ["0", "-2"])
def test_det_every_must_be_positive(tmp_path, monkeypatch, capsys, command, bad):
    monkeypatch.setattr(bench, "run_benchmark", lambda *a, **k: pytest.fail("must not run"))
    extra = ["-o", str(tmp_path / "o.json")] if command == "extract" else []
    with pytest.raises(SystemExit) as exc:
        main([command, str(tmp_path / "clip.avi"), *extra, "--det-every", bad])
    assert exc.value.code == 2


def test_count_live(tmp_path, capsys):
    fixture = _fixture(tmp_path / "squat-01.json")
    assert main(["count", str(fixture), "--exercise", "squat", "--live"]) == 0
    out = capsys.readouterr().out
    assert "set 1 rep 5:" in out
    assert "squat: 5 reps (0 partial) in 1 set(s), live counter" in out


def test_golden_prints_per_side_counts(tmp_path, capsys):
    from synthetic import one_arm_row_both_sides

    one_arm_row_both_sides().save(tmp_path / "row.json")
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text(
        "sets:\n  - {fixture: row.json, exercise: dumbbell_row, reps_per_side: {left: 5, right: 5}}\n"
        "  - {fixture: row.json, exercise: dumbbell_row, reps_per_side: {right: 5}}\n"
    )
    assert main(["golden", "--manifest", str(manifest)]) == 0
    out = capsys.readouterr().out
    assert "expected L5/R5  counted L5/R5" in out
    assert "expected R5  counted L5/R5" in out  # the left arm is printed, not checked
