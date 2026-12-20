import gzip
import json
import time

import numpy as np
import pytest

from gymvision.keypoints import HALPE26, KP, N_KEYPOINTS, SKELETON_EDGES, KeypointSequence


def _seq(n=3):
    t = np.arange(n) / 30.0
    kps = np.random.default_rng(0).uniform(0, 1000, (n, N_KEYPOINTS, 3))
    kps[:, :, 2] = 0.8
    return KeypointSequence(t=t, kps=kps, width=1080, height=1920, source="squat-01.mov")


def test_halpe26_indices():
    assert N_KEYPOINTS == 26 == len(HALPE26)
    assert KP["left_shoulder"] == 5
    assert KP["left_knee"] == 13
    assert KP["right_heel"] == 25


def test_skeleton_edges_use_known_names():
    for a, b in SKELETON_EDGES:
        assert a in KP and b in KP


def test_json_round_trip_with_missing_frame(tmp_path):
    seq = _seq()
    seq.kps[1] = np.nan
    path = tmp_path / "s.json"
    seq.save(path)
    loaded = KeypointSequence.load(path)
    assert loaded.source == "squat-01.mov"
    assert (loaded.width, loaded.height) == (1080, 1920)
    np.testing.assert_allclose(loaded.t, seq.t, atol=1e-4)
    assert np.isnan(loaded.kps[1]).all()
    np.testing.assert_allclose(loaded.kps[0, :, :2], seq.kps[0, :, :2], atol=0.05)
    np.testing.assert_allclose(loaded.kps[0, :, 2], seq.kps[0, :, 2], atol=0.0005)


def test_gzip_round_trip(tmp_path):
    seq = _seq()
    path = tmp_path / "s.json.gz"
    seq.save(path)
    assert path.read_bytes()[:2] == b"\x1f\x8b"  # gzip magic
    np.testing.assert_allclose(KeypointSequence.load(path).kps[:, :, :2], seq.kps[:, :, :2], atol=0.05)


def test_rejects_bad_shape():
    with pytest.raises(ValueError):
        KeypointSequence(t=np.zeros(2), kps=np.zeros((3, 26, 3)), width=1, height=1)


def test_rejects_unknown_version():
    d = _seq().to_dict()
    d["version"] = 99
    with pytest.raises(ValueError):
        KeypointSequence.from_dict(d)


def test_rejects_frame_count_mismatch():
    d = _seq().to_dict()
    d["frames"] = d["frames"][:-1]
    with pytest.raises(ValueError):
        KeypointSequence.from_dict(d)


@pytest.mark.parametrize(
    "t", [[0.0, np.nan, 0.1], [0.0, np.inf, 0.1], [0.0, 0.2, 0.1]], ids=["nan", "inf", "decreasing"]
)
def test_rejects_bad_timestamps(t):
    with pytest.raises(ValueError):
        KeypointSequence(t=np.array(t), kps=np.zeros((3, N_KEYPOINTS, 3)), width=1, height=1)


def test_equal_timestamps_are_allowed():
    KeypointSequence(t=np.array([0.0, 0.1, 0.1]), kps=np.zeros((3, N_KEYPOINTS, 3)), width=1, height=1)


def test_numpy_metadata_is_coerced(tmp_path):
    seq = KeypointSequence(
        t=np.zeros(1),
        kps=np.zeros((1, N_KEYPOINTS, 3)),
        width=np.int64(1080),
        height=np.int64(1920),
        source=np.str_("a.mov"),
    )
    assert type(seq.width) is int and type(seq.height) is int and type(seq.source) is str
    seq.save(tmp_path / "s.json")  # np.int64 is not JSON serializable


def test_equality_is_identity_and_does_not_raise():
    a = _seq()
    assert a == a
    assert a != _seq()


def test_missing_values_are_written_as_null(tmp_path):
    seq = _seq()
    seq.kps[0, KP["left_wrist"]] = np.nan
    path = tmp_path / "s.json"
    seq.save(path)
    text = path.read_text()
    assert "NaN" not in text
    frame = json.loads(text)["frames"][0]
    assert frame[3 * KP["left_wrist"] : 3 * KP["left_wrist"] + 3] == [None, None, None]
    loaded = KeypointSequence.load(path)
    assert np.isnan(loaded.kps[0, KP["left_wrist"]]).all()
    assert not np.isnan(loaded.kps[0, KP["right_wrist"]]).any()


def test_reads_old_files_with_nan(tmp_path):
    d = _seq().to_dict()
    d["frames"][0][0] = float("nan")
    path = tmp_path / "old.json"
    path.write_text(json.dumps(d))  # allow_nan=True: writes a bare NaN
    assert "NaN" in path.read_text()
    assert np.isnan(KeypointSequence.load(path).kps[0, 0, 0])


def test_gzip_output_is_deterministic(tmp_path, monkeypatch):
    seq = _seq()
    path = tmp_path / "a.json.gz"
    seq.save(path)
    before = path.read_bytes()
    real_time = time.time
    monkeypatch.setattr(time, "time", lambda: real_time() + 3600.0)  # a rewrite an hour later
    seq.save(path)
    assert path.read_bytes() == before
    seq.save(tmp_path / "b.json.gz")  # the file name is not embedded either
    assert (tmp_path / "b.json.gz").read_bytes() == before
    assert json.loads(gzip.decompress(before).decode("utf-8")) == seq.to_dict()


@pytest.mark.parametrize("channel", [0, 1, 2], ids=["x", "y", "conf"])
def test_infinite_values_become_missing_with_a_warning(tmp_path, channel):
    kps = np.zeros((3, N_KEYPOINTS, 3))
    kps[1, KP["left_wrist"], channel] = np.inf
    kps[2, KP["left_knee"], channel] = -np.inf
    with pytest.warns(RuntimeWarning, match="2 infinite"):
        seq = KeypointSequence(t=np.arange(3) / 30.0, kps=kps, width=1, height=1)
    assert np.isnan(seq.kps[1, KP["left_wrist"], channel])
    assert np.isnan(seq.kps[2, KP["left_knee"], channel])
    assert not np.isinf(seq.kps).any()
    seq.save(tmp_path / "s.json")  # used to fail here, after a whole extraction


def test_nan_values_do_not_warn(recwarn):
    kps = np.zeros((2, N_KEYPOINTS, 3))
    kps[1] = np.nan
    KeypointSequence(t=np.arange(2) / 30.0, kps=kps, width=1, height=1)
    assert not [w for w in recwarn if issubclass(w.category, RuntimeWarning)]


def test_infinite_values_in_an_old_file_become_missing(tmp_path):
    d = _seq().to_dict()
    d["frames"][0][0] = float("inf")
    path = tmp_path / "old.json"
    path.write_text(json.dumps(d))  # allow_nan=True: writes a bare Infinity
    with pytest.warns(RuntimeWarning, match="infinite"):
        assert np.isnan(KeypointSequence.load(path).kps[0, 0, 0])


def test_meta_round_trips(tmp_path):
    seq = _seq()
    seq.meta = {"mode": "balanced", "det_every": 3}
    for name in ("m.json", "m.json.gz"):
        seq.save(tmp_path / name)
        assert KeypointSequence.load(tmp_path / name).meta == {"mode": "balanced", "det_every": 3}


def test_no_meta_writes_the_old_format(tmp_path):
    d = _seq().to_dict()
    assert "meta" not in d  # fixtures without metadata stay byte-for-byte what they were
    assert set(d) == {"version", "keypoint_format", "source", "width", "height", "t", "frames"}


def test_files_without_meta_load_with_empty_meta():
    assert KeypointSequence.from_dict(_seq().to_dict()).meta == {}
