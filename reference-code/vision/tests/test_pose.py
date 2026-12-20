import numpy as np
import pytest

from gymvision.pose import (
    TRACK_BOX_EXPANSION,
    TRACK_MIN_SCORE,
    RtmlibEstimator,
    bbox_from_keypoints,
    select_main_person,
)


def _person(x0, y0, size, conf=0.9):
    kps = np.zeros((26, 2))
    kps[:, 0] = x0 + np.linspace(0, size, 26)
    kps[:, 1] = y0 + np.linspace(0, size, 26)
    return kps, np.full(26, conf)


def test_no_people():
    assert select_main_person(np.zeros((0, 26, 2)), np.zeros((0, 26))) is None


def test_picks_the_largest_person():
    small, big = _person(0, 0, 50), _person(100, 100, 300)
    out = select_main_person(np.stack([small[0], big[0]]), np.stack([small[1], big[1]]))
    assert out.shape == (26, 3)
    np.testing.assert_allclose(out[:, :2], big[0])
    np.testing.assert_allclose(out[:, 2], 0.9)


def test_ignores_low_confidence_people():
    faint_big, clear_small = _person(0, 0, 500, conf=0.1), _person(0, 0, 50, conf=0.9)
    out = select_main_person(np.stack([faint_big[0], clear_small[0]]), np.stack([faint_big[1], clear_small[1]]))
    np.testing.assert_allclose(out[:, :2], clear_small[0])


def test_everyone_low_confidence_is_none():
    kps, scores = _person(0, 0, 300, conf=0.1)
    assert select_main_person(kps[None], scores[None]) is None


class FakeSession:
    def __init__(self, providers):
        self._providers = list(providers)

    def get_providers(self):
        return list(self._providers)


class FakeDetector:
    def __init__(self, providers, boxes=None):
        self.session = FakeSession(providers)
        self.boxes = np.zeros((0, 4)) if boxes is None else np.asarray(boxes, dtype=float)

    def __call__(self, frame):
        return self.boxes


class FakePoseModel:
    """Mimics rtmlib 0.0.16 RTMPose: no boxes -> one whole-frame box."""

    def __init__(self, providers):
        self.session = FakeSession(providers)
        self.calls = 0

    def __call__(self, frame, bboxes=()):
        self.calls += 1
        if len(bboxes) == 0:
            bboxes = [[0, 0, frame.shape[1], frame.shape[0]]]
        n = len(bboxes)
        return np.ones((n, 26, 2)), np.full((n, 26), 0.9)


CUDA = ["CUDAExecutionProvider", "CPUExecutionProvider"]
CPU = ["CPUExecutionProvider"]


class FakeModel:
    def __init__(self, det_providers=CUDA, pose_providers=CUDA, boxes=None):
        self.det_model = FakeDetector(det_providers, boxes)
        self.pose_model = FakePoseModel(pose_providers)


def test_rtmlib_estimator_records_active_providers():
    est = RtmlibEstimator(device="cuda", model=FakeModel())
    assert est.providers == {"det": CUDA, "pose": CUDA}


def test_rtmlib_estimator_refuses_silent_cpu_fallback():
    with pytest.raises(RuntimeError, match=r"det.*CPUExecutionProvider"):
        RtmlibEstimator(device="cuda", model=FakeModel(det_providers=CPU))


def test_rtmlib_estimator_checks_the_pose_model_too():
    with pytest.raises(RuntimeError, match=r"pose.*CPUExecutionProvider"):
        RtmlibEstimator(device="cuda:0", model=FakeModel(pose_providers=CPU))


def test_rtmlib_estimator_returns_nobody_when_the_detector_finds_nobody():
    for no_boxes in (np.zeros((0, 4)), np.array([])):  # rtmlib's YOLOX returns either
        model = FakeModel()
        model.det_model.boxes = no_boxes
        kps, scores = RtmlibEstimator(device="cuda", model=model)(np.zeros((48, 64, 3), np.uint8))
        assert kps.shape == (0, 26, 2)
        assert scores.shape == (0, 26)
        assert model.pose_model.calls == 0  # no whole-frame fallback box


def test_rtmlib_estimator_runs_pose_on_detected_boxes():
    model = FakeModel(boxes=[[0, 0, 10, 20], [5, 5, 30, 40]])
    kps, scores = RtmlibEstimator(device="cuda", model=model)(np.zeros((48, 64, 3), np.uint8))
    assert kps.shape == (2, 26, 2)
    assert scores.shape == (2, 26)
    assert model.pose_model.calls == 1


def test_a_person_with_zero_area_is_still_a_person():
    kps = np.full((1, 26, 2), 100.0)  # every confident point in one spot
    out = select_main_person(kps, np.full((1, 26), 0.9))
    assert out is not None
    np.testing.assert_allclose(out[:, :2], kps[0])


def test_a_person_with_area_beats_a_zero_area_one():
    flat, real = np.full((26, 2), 100.0), _person(0, 0, 50)
    out = select_main_person(np.stack([flat, real[0]]), np.stack([np.full(26, 0.9), real[1]]))
    np.testing.assert_allclose(out[:, :2], real[0])


def test_rtmlib_estimator_cpu_device_allows_cpu_provider():
    est = RtmlibEstimator(device="cpu", model=FakeModel(det_providers=CPU, pose_providers=CPU))
    assert est.providers == {"det": CPU, "pose": CPU}


# --- detector every N frames -------------------------------------------------------------------------------------

FRAME = np.zeros((480, 640, 3), np.uint8)  # height 480, width 640


def _kps_in(box, conf=0.9):
    """26 keypoints spread over `box` (x0, y0, x1, y1), all at `conf`."""
    x0, y0, x1, y1 = box
    kps = np.column_stack([np.linspace(x0, x1, 26), np.linspace(y0, y1, 26)])
    return kps, np.full(26, conf)


class CountingDetector(FakeDetector):
    def __init__(self, providers=CUDA, boxes=None):
        super().__init__(providers, boxes)
        self.calls = 0

    def __call__(self, frame):
        self.calls += 1
        return self.boxes


class ScriptedPoseModel:
    """Records the boxes it gets; per call returns the next scripted (kps, scores) or one person per box."""

    def __init__(self, script=None, providers=CUDA):
        self.session = FakeSession(providers)
        self.script = list(script or [])
        self.bboxes: list[np.ndarray] = []

    @property
    def calls(self):
        return len(self.bboxes)

    def __call__(self, frame, bboxes=()):
        assert len(bboxes) > 0, "the pose model must never get an empty box list"
        self.bboxes.append(np.asarray(bboxes, dtype=float).copy())
        if self.script:
            kps, scores = self.script.pop(0)
            return np.asarray(kps, dtype=float), np.asarray(scores, dtype=float)
        people = [_kps_in(b) for b in np.asarray(bboxes, dtype=float)]
        return np.stack([p[0] for p in people]), np.stack([p[1] for p in people])


class TrackingModel:
    def __init__(self, boxes=((100, 50, 300, 400),), script=None):
        self.det_model = CountingDetector(boxes=boxes)
        self.pose_model = ScriptedPoseModel(script)


def _run(est, n):
    return [est(FRAME) for _ in range(n)]


def test_bbox_from_keypoints_mirrors_rtmlib_pose_to_bbox():
    kps = np.array([[100.0, 200.0], [300.0, 100.0], [200.0, 400.0]])
    box = bbox_from_keypoints(kps, np.full(3, 0.9), width=640, height=480)
    # min/max box (100, 100, 300, 400), centre (200, 250), half-sizes 100 x 150 grown by 1.25
    np.testing.assert_allclose(box, [75.0, 62.5, 325.0, 437.5])


def test_bbox_from_keypoints_constants():
    assert TRACK_MIN_SCORE == 0.3
    assert TRACK_BOX_EXPANSION == 1.25


def test_bbox_from_keypoints_ignores_points_below_the_floor():
    kps = np.array([[100.0, 200.0], [300.0, 100.0], [200.0, 400.0], [5000.0, -3000.0]])
    scores = np.array([0.9, 0.9, TRACK_MIN_SCORE, TRACK_MIN_SCORE - 0.01])  # the floor itself counts
    box = bbox_from_keypoints(kps, scores, width=640, height=480)
    np.testing.assert_allclose(box, [75.0, 62.5, 325.0, 437.5])


def test_bbox_from_keypoints_clips_to_the_frame():
    kps = np.array([[10.0, 10.0], [630.0, 470.0]])
    box = bbox_from_keypoints(kps, np.full(2, 0.9), width=640, height=480)
    np.testing.assert_allclose(box, [0.0, 0.0, 640.0, 480.0])


def test_bbox_from_keypoints_needs_two_confident_points():
    kps = np.array([[100.0, 200.0], [300.0, 100.0], [200.0, 400.0]])
    assert bbox_from_keypoints(kps, np.array([0.9, 0.1, 0.1]), width=640, height=480) is None
    assert bbox_from_keypoints(kps, np.zeros(3), width=640, height=480) is None
    assert bbox_from_keypoints(kps, np.array([0.9, 0.9, 0.1]), width=640, height=480) is not None


def test_bbox_from_keypoints_rejects_an_empty_box():
    same_spot = np.full((3, 2), 100.0)
    assert bbox_from_keypoints(same_spot, np.full(3, 0.9), width=640, height=480) is None
    off_frame = np.array([[700.0, 100.0], [900.0, 300.0]])  # wholly right of a 640-wide frame
    assert bbox_from_keypoints(off_frame, np.full(2, 0.9), width=640, height=480) is None


def test_bbox_from_keypoints_skips_non_finite_points():
    kps = np.array([[100.0, 200.0], [300.0, 100.0], [np.nan, 400.0], [200.0, 400.0]])
    box = bbox_from_keypoints(kps, np.full(4, 0.9), width=640, height=480)
    np.testing.assert_allclose(box, [75.0, 62.5, 325.0, 437.5])


@pytest.mark.parametrize(("det_every", "expected"), [(1, 10), (3, 4), (5, 2)])
def test_detector_runs_every_n_frames(det_every, expected):
    model = TrackingModel()
    _run(RtmlibEstimator(device="cuda", model=model, det_every=det_every), 10)
    assert model.det_model.calls == expected  # N=3: frames 0, 3, 6, 9; N=5: frames 0, 5
    assert model.pose_model.calls == 10


def test_detector_runs_on_the_expected_frames():
    model = TrackingModel()
    est = RtmlibEstimator(device="cuda", model=model, det_every=3)
    ran = []
    for _ in range(10):
        before = model.det_model.calls
        est(FRAME)
        ran.append(model.det_model.calls > before)
    assert [i for i, r in enumerate(ran) if r] == [0, 3, 6, 9]


def test_det_every_must_be_at_least_one():
    for bad in (0, -1):
        with pytest.raises(ValueError, match="det_every"):
            RtmlibEstimator(device="cuda", model=TrackingModel(), det_every=bad)


def test_det_every_one_is_the_old_behaviour():
    boxes = np.array([[100.0, 50.0, 300.0, 400.0], [400.0, 60.0, 600.0, 450.0]])
    script = [_kps_in((110 + i, 60, 290, 390)) for i in range(6)]
    script = [(k[None], s[None]) for k, s in script]
    model = TrackingModel(boxes=boxes, script=list(script))
    est = RtmlibEstimator(device="cuda", model=model)  # default det_every
    outs = _run(est, 6)
    assert model.det_model.calls == 6
    for got in model.pose_model.bboxes:
        np.testing.assert_array_equal(got, boxes)  # always the detector's boxes, never tracked ones
    for (kps, scores), (want_kps, want_scores) in zip(outs, script, strict=True):
        np.testing.assert_array_equal(kps, want_kps)
        np.testing.assert_array_equal(scores, want_scores)


def test_tracked_frames_use_boxes_from_the_last_output():
    people = [
        (np.stack([a[0], b[0]]), np.stack([a[1], b[1]]))
        for a, b in [
            (_kps_in((100, 50, 300, 400)), _kps_in((400, 60, 600, 450))),
            (_kps_in((110, 55, 310, 405)), _kps_in((390, 70, 590, 440))),
            (_kps_in((120, 52, 320, 410)), _kps_in((380, 65, 600, 470))),
        ]
    ]
    model = TrackingModel(boxes=[[90, 40, 310, 410], [395, 55, 605, 455]], script=list(people))
    est = RtmlibEstimator(device="cuda", model=model, det_every=3)
    outs = _run(est, 3)
    assert model.det_model.calls == 1
    for frame_index in (1, 2):
        kps, scores = outs[frame_index - 1]
        expected = [bbox_from_keypoints(kps[i], scores[i], width=640, height=480) for i in range(len(kps))]
        np.testing.assert_allclose(model.pose_model.bboxes[frame_index], np.stack(expected))


def _trace(est, model, n, boxes_at=None):
    """Run n frames: the frames the detector ran on, the frames pose ran on, and every output.

    `boxes_at(i)` sets what the detector would find on frame i (a list of boxes, possibly empty).
    """
    det, pose, outs = [], [], []
    for i in range(n):
        if boxes_at is not None:
            model.det_model.boxes = np.asarray(boxes_at(i), dtype=float).reshape(-1, 4)
        det_before, pose_before = model.det_model.calls, model.pose_model.calls
        outs.append(est(FRAME))
        if model.det_model.calls > det_before:
            det.append(i)
        if model.pose_model.calls > pose_before:
            pose.append(i)
    return det, pose, outs


def _assert_nobody(out):
    kps, scores = out
    assert kps.shape == (0, 26, 2)
    assert scores.shape == (0, 26)


def test_an_empty_scene_keeps_the_detector_cadence():
    model = TrackingModel(boxes=np.zeros((0, 4)))
    det, pose, outs = _trace(RtmlibEstimator(device="cuda", model=model, det_every=5), model, 12)
    assert det == [0, 5, 10]  # nobody found: wait for the next scheduled detection, not the next frame
    assert pose == []
    for out in outs:
        _assert_nobody(out)


def test_a_person_entering_an_empty_scene_is_found_on_the_next_detector_frame():
    model = TrackingModel()
    est = RtmlibEstimator(device="cuda", model=model, det_every=5)
    det, pose, outs = _trace(est, model, 13, boxes_at=lambda i: [] if i < 7 else [[100, 50, 300, 400]])
    assert det == [0, 5, 10]
    assert pose == [10, 11, 12]  # appeared on frame 7, first posed on frame 10, then tracked
    for out in outs[:10]:
        _assert_nobody(out)
    assert outs[10][0].shape == (1, 26, 2)


def test_a_detection_without_a_usable_box_keeps_the_cadence():
    faint = _kps_in((100, 50, 300, 400), conf=TRACK_MIN_SCORE - 0.05)
    model = TrackingModel(script=[(faint[0][None], faint[1][None])])
    det, pose, outs = _trace(RtmlibEstimator(device="cuda", model=model, det_every=5), model, 7)
    assert det == [0, 5]  # the detector found someone but their pose gave no box: still wait for frame 5
    assert pose == [0, 5, 6]
    np.testing.assert_array_equal(outs[0][1], faint[1][None])  # the detector frame still returns its pose
    for out in outs[1:5]:
        _assert_nobody(out)


def test_losing_a_tracked_person_redetects_on_the_next_frame():
    clear = _kps_in((100, 50, 300, 400))
    faint = _kps_in((100, 50, 300, 400), conf=TRACK_MIN_SCORE - 0.05)
    model = TrackingModel(script=[(clear[0][None], clear[1][None]), (faint[0][None], faint[1][None])])
    det, pose, _ = _trace(RtmlibEstimator(device="cuda", model=model, det_every=5), model, 8)
    assert det == [0, 2, 7]  # frame 1 (tracked) lost them, so frame 2 detects; the cadence restarts there
    assert pose == list(range(8))
    np.testing.assert_allclose(model.pose_model.bboxes[2], model.det_model.boxes)


def test_det_every_one_detects_on_every_frame_of_an_empty_scene():
    model = TrackingModel(boxes=np.zeros((0, 4)))
    det, pose, outs = _trace(RtmlibEstimator(device="cuda", model=model), model, 6)
    assert det == list(range(6))
    assert pose == []
    for out in outs:
        _assert_nobody(out)


def test_det_every_one_detects_on_every_frame_when_people_come_and_go():
    model = TrackingModel()
    est = RtmlibEstimator(device="cuda", model=model)
    det, pose, _ = _trace(est, model, 8, boxes_at=lambda i: [[100, 50, 300, 400]] if i % 3 else [])
    assert det == list(range(8))
    assert pose == [i for i in range(8) if i % 3]


# --- warm-up -----------------------------------------------------------------------------------------------------


def test_warmup_runs_the_detector_and_pose_on_the_full_frame():
    model = TrackingModel(boxes=np.zeros((0, 4)))  # nobody there: pose still runs
    est = RtmlibEstimator(device="cuda", model=model, det_every=5)
    est.warmup(FRAME)
    assert model.det_model.calls == 1
    assert model.pose_model.calls == 1
    np.testing.assert_array_equal(model.pose_model.bboxes[0], [[0.0, 0.0, 640.0, 480.0]])


def test_warmup_leaves_a_fresh_estimator_fresh():
    model = TrackingModel()
    est = RtmlibEstimator(device="cuda", model=model, det_every=5)
    est.warmup(FRAME)
    det, pose, _ = _trace(est, model, 6)
    assert det == [0, 5]  # the first real frame detects, as on a fresh estimator
    assert pose == list(range(6))
    np.testing.assert_allclose(model.pose_model.bboxes[1], model.det_model.boxes)  # not the warm-up's full frame


def test_warmup_does_not_touch_the_tracking_state():
    model = TrackingModel()
    est = RtmlibEstimator(device="cuda", model=model, det_every=5)
    outs = _run(est, 2)  # frame 0 detects, frame 1 tracks
    est.warmup(FRAME)
    det_calls = model.det_model.calls
    _run(est, 3)  # frames 2-4 keep tracking from frame 1's output; frame 5 would be the next detection
    assert model.det_model.calls == det_calls
    kps, scores = outs[1]
    np.testing.assert_allclose(model.pose_model.bboxes[3], [bbox_from_keypoints(kps[0], scores[0], 640, 480)])


def test_tracking_drops_people_without_a_usable_box():
    clear, faint = _kps_in((100, 50, 300, 400)), _kps_in((400, 60, 600, 450), conf=0.1)
    model = TrackingModel(
        boxes=[[90, 40, 310, 410], [395, 55, 605, 455]],
        script=[(np.stack([clear[0], faint[0]]), np.stack([clear[1], faint[1]]))],
    )
    est = RtmlibEstimator(device="cuda", model=model, det_every=5)
    _run(est, 2)
    assert model.det_model.calls == 1
    tracked = model.pose_model.bboxes[1]
    assert tracked.shape == (1, 4)
    np.testing.assert_allclose(tracked[0], bbox_from_keypoints(clear[0], clear[1], width=640, height=480))


def test_last_detected_and_a_det_every_changed_mid_stream():
    model = TrackingModel()
    est = RtmlibEstimator(device="cuda", model=model, det_every=5)
    ran = []
    for i in range(12):
        if i == 6:
            est.det_every = 3  # the adaptive controller changes it between frames
        est(FRAME)
        ran.append(est.last_detected)
    assert [i for i, r in enumerate(ran) if r] == [0, 5, 8, 11]


def _fake_rtmlib(monkeypatch):
    """rtmlib 0.0.16's shape (GPU image only): BaseTool builds each ONNX Runtime session with
    providers=[RTMLIB_SETTINGS["onnxruntime"][device]], unless the device is "cuda:N" and not a key there."""
    import sys
    import types

    settings = {"onnxruntime": {"cpu": "CPUExecutionProvider", "cuda": "CUDAExecutionProvider"}}
    built = []

    class BodyWithFeet:
        def __init__(self, mode, backend, device):
            ort = settings["onnxruntime"]
            built.append(ort[device] if device in ort else ("CUDAExecutionProvider", {"device_id": 1}))
            fake = FakeModel()
            self.det_model, self.pose_model = fake.det_model, fake.pose_model

    base = types.ModuleType("rtmlib.tools.base")
    base.RTMLIB_SETTINGS = settings
    tools = types.ModuleType("rtmlib.tools")
    tools.base = base
    rtmlib = types.ModuleType("rtmlib")
    rtmlib.BodyWithFeet, rtmlib.tools = BodyWithFeet, tools
    for name, module in {"rtmlib": rtmlib, "rtmlib.tools": tools, "rtmlib.tools.base": base}.items():
        monkeypatch.setitem(sys.modules, name, module)
    return settings, built


GIB = 1 << 30


def test_the_cuda_sessions_get_a_memory_cap(monkeypatch):
    """The GPU is shared with training: each process's two sessions (detector, pose) get half of
    GYM_VISION_GPU_MEM_GB (default 1: the balanced models use about 0.7 GB) as ONNX Runtime's gpu_mem_limit.
    rtmlib's settings are as they were after."""
    monkeypatch.delenv("GYM_VISION_GPU_MEM_GB", raising=False)
    settings, built = _fake_rtmlib(monkeypatch)
    RtmlibEstimator(device="cuda")
    assert built == [("CUDAExecutionProvider", {"gpu_mem_limit": GIB // 2})]
    assert settings["onnxruntime"]["cuda"] == "CUDAExecutionProvider"


def test_the_memory_cap_is_configurable_and_keeps_the_device_id(monkeypatch):
    settings, built = _fake_rtmlib(monkeypatch)
    monkeypatch.setenv("GYM_VISION_GPU_MEM_GB", "3")
    RtmlibEstimator(device="cuda:1")
    RtmlibEstimator(device="cuda", gpu_mem_gb=1.0)
    assert built == [
        ("CUDAExecutionProvider", {"gpu_mem_limit": 3 * GIB // 2, "device_id": 1}),
        ("CUDAExecutionProvider", {"gpu_mem_limit": GIB // 2}),
    ]
    assert "cuda:1" not in settings["onnxruntime"]


def test_no_memory_cap_with_zero_or_on_the_cpu(monkeypatch):
    settings, built = _fake_rtmlib(monkeypatch)
    monkeypatch.setenv("GYM_VISION_GPU_MEM_GB", "0")
    RtmlibEstimator(device="cuda")
    monkeypatch.delenv("GYM_VISION_GPU_MEM_GB")
    RtmlibEstimator(device="cpu")
    assert built == ["CUDAExecutionProvider", "CPUExecutionProvider"]
