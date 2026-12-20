import tomllib
from pathlib import Path

PYPROJECT = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())


def test_gpu_extra_pins_the_image_versions():
    gpu = PYPROJECT["project"]["optional-dependencies"]["gpu"]
    assert sorted(gpu) == ["onnxruntime-gpu==1.32.0", "rtmlib==0.0.16"]


def test_rtmlib_cannot_drag_in_cpu_onnxruntime_or_gui_opencv():
    # rtmlib 0.0.16 requires onnxruntime (CPU) and opencv-python/-contrib; either would shadow the GPU runtime or
    # the headless cv2, and a CPU onnxruntime is exactly the silent 10x slowdown from the proof of concept.
    excluded = set(PYPROJECT["tool"]["uv"]["exclude-dependencies"])
    assert {"onnxruntime", "opencv-python", "opencv-contrib-python"} <= excluded
