import cv2
import numpy as np
import pytest

from gymvision.extract import extract_keypoints
from gymvision.video import iter_frames, prepare_frame, video_fps


def make_video(path, n=12, size=(64, 48), fps=30.0):
    w, h = size
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (w, h))
    for i in range(n):
        writer.write(np.full((h, w, 3), (i * 10) % 255, np.uint8))
    writer.release()
    return path


class FakeEstimator:
    def __init__(self, people=1):
        self.people = people

    def __call__(self, frame):
        if self.people == 0:
            return np.zeros((0, 26, 2)), np.zeros((0, 26))
        kps = np.tile(np.linspace(1.0, 20.0, 26)[:, None], (1, 2))[None]
        return kps, np.full((1, 26), 0.9)


def test_iter_frames_yields_timestamps(tmp_path):
    frames = list(iter_frames(make_video(tmp_path / "clip.avi")))
    assert len(frames) == 12
    assert frames[1][0] == pytest.approx(1 / 30)
    assert frames[0][1].shape == (48, 64, 3)


def make_marked_video(path, size=(64, 48)):
    """Black frames with a white 16x16 block in the top-left corner."""
    w, h = size
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 30.0, (w, h))
    frame = np.zeros((h, w, 3), np.uint8)
    frame[:16, :16] = 255
    for _ in range(3):
        writer.write(frame)
    writer.release()
    return path


def _bright_corner(frame):
    h, w = frame.shape[:2]
    corners = {
        "top-left": frame[:8, :8],
        "top-right": frame[:8, w - 8 :],
        "bottom-left": frame[h - 8 :, :8],
        "bottom-right": frame[h - 8 :, w - 8 :],
    }
    return [name for name, patch in corners.items() if patch.mean() > 200]


@pytest.mark.parametrize(
    ("rotate", "shape", "corner"),
    [
        (0, (48, 64), "top-left"),
        (90, (64, 48), "top-right"),
        (180, (48, 64), "bottom-right"),
        (270, (64, 48), "bottom-left"),
    ],
)
def test_iter_frames_rotates_clockwise(tmp_path, rotate, shape, corner):
    _, frame = next(iter_frames(make_marked_video(tmp_path / "clip.avi"), rotate=rotate))
    assert frame.shape[:2] == shape
    assert _bright_corner(frame) == [corner]


class FakeCapture:
    """Stands in for cv2.VideoCapture: records set() calls and reports a given fps."""

    instances = []

    def __init__(self, path, fps=30.0, n=3):
        self.fps, self.n, self.sets = fps, n, []
        FakeCapture.instances.append(self)

    def isOpened(self):
        return True

    def set(self, prop, value):
        self.sets.append((prop, value))
        return True

    def get(self, prop):
        return self.fps if prop == cv2.CAP_PROP_FPS else 0.0

    def read(self):
        if self.n == 0:
            return False, None
        self.n -= 1
        return True, np.zeros((4, 6, 3), np.uint8)

    def release(self):
        pass


def _fake_capture(monkeypatch, fps):
    import gymvision.video as video

    FakeCapture.instances = []
    monkeypatch.setattr(video.cv2, "VideoCapture", lambda path: FakeCapture(path, fps))


def test_capture_respects_the_phone_rotation_metadata(monkeypatch):
    _fake_capture(monkeypatch, 30.0)
    list(iter_frames("phone.mp4"))
    video_fps("phone.mp4")
    assert all((cv2.CAP_PROP_ORIENTATION_AUTO, 1) in cap.sets for cap in FakeCapture.instances)
    assert len(FakeCapture.instances) == 2


@pytest.mark.parametrize("bad_fps", [0.0, float("nan"), -1.0])
def test_missing_fps_falls_back_to_30_with_a_warning(monkeypatch, capsys, bad_fps):
    _fake_capture(monkeypatch, bad_fps)
    assert video_fps("odd.mp4") == 30.0
    assert "fps" in capsys.readouterr().err
    frames = list(iter_frames("odd.mp4"))
    assert [t for t, _ in frames] == pytest.approx([0.0, 1 / 30, 2 / 30])
    assert "odd.mp4" in capsys.readouterr().err


def test_good_fps_does_not_warn(monkeypatch, capsys):
    _fake_capture(monkeypatch, 24.0)
    assert [t for t, _ in iter_frames("phone.mp4")] == pytest.approx([0.0, 1 / 24, 2 / 24])
    assert capsys.readouterr().err == ""


def test_video_fps(tmp_path):
    assert video_fps(make_video(tmp_path / "clip.avi")) == pytest.approx(30.0)


def test_bad_rotation_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        next(iter_frames(make_video(tmp_path / "clip.avi"), rotate=45))


def test_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        next(iter_frames(tmp_path / "nope.mp4"))


def test_extract_keypoints(tmp_path):
    seq = extract_keypoints(make_video(tmp_path / "clip.avi"), FakeEstimator())
    assert len(seq) == 12
    assert (seq.width, seq.height) == (64, 48)
    assert seq.source == "clip.avi"
    np.testing.assert_allclose(seq.kps[0, :, 2], 0.9)


def test_extract_with_rotation_swaps_size(tmp_path):
    seq = extract_keypoints(make_video(tmp_path / "clip.avi"), FakeEstimator(), rotate=90)
    assert (seq.width, seq.height) == (48, 64)


def test_extract_without_a_person_gives_nan_frames(tmp_path):
    seq = extract_keypoints(make_video(tmp_path / "clip.avi"), FakeEstimator(people=0))
    assert np.isnan(seq.kps).all()


def test_prepare_frame_downscales_then_rotates():
    frame = np.zeros((200, 400, 3), np.uint8)
    frame[:20, :20] = 255  # top-left corner
    out = prepare_frame(frame, rotate=90, max_side=100)
    assert out.shape == (100, 50, 3)
    assert out[:5, -5:].min() == 255  # 90 deg clockwise: top-left goes to top-right
    assert out[-5:, :5].max() == 0


def test_prepare_frame_leaves_small_frames_alone():
    frame = np.zeros((48, 64, 3), np.uint8)
    assert prepare_frame(frame, rotate=0, max_side=1920) is frame
    assert prepare_frame(frame, rotate=0, max_side=None) is frame


def test_prepare_frame_rejects_bad_rotation():
    with pytest.raises(ValueError):
        prepare_frame(np.zeros((4, 4, 3), np.uint8), rotate=45)


def test_extract_downscales_before_rotating(tmp_path):
    seq = extract_keypoints(make_video(tmp_path / "clip.avi"), FakeEstimator(), rotate=270, max_side=32)
    assert (seq.width, seq.height) == (24, 32)


def test_extract_downscales_large_frames(tmp_path):
    seq = extract_keypoints(make_video(tmp_path / "clip.avi"), FakeEstimator(), max_side=32)
    assert (seq.width, seq.height) == (32, 24)
