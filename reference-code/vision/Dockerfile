# gymvision GPU image: CUDA 13.0 + cuDNN 9, rtmlib on onnxruntime-gpu 1.32 (built for CUDA 13).
# Dependencies come from uv.lock (the pinned `gpu` extra). [tool.uv] exclude-dependencies drops rtmlib's
# CPU onnxruntime and GUI opencv, so onnxruntime-gpu and opencv-python-headless are the only ones installed.
FROM nvidia/cuda:13.0.2-cudnn-runtime-ubuntu24.04
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy UV_NO_CACHE=1 UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 ca-certificates v4l-utils \
 && rm -rf /var/lib/apt/lists/*
# uv is mounted for each `uv sync` only: the image does not keep it (nothing runs it at run time). astral/uv is the
# Docker Hub mirror of ghcr.io/astral-sh/uv (the box has stale ghcr.io credentials that break anonymous pulls).
WORKDIR /app
# Dependencies first: a code change rebuilds only the small project layer below.
COPY pyproject.toml uv.lock .python-version ./
RUN --mount=from=astral/uv:0.11.6,source=/uv,target=/usr/local/bin/uv uv sync --frozen --no-dev --extra gpu --no-install-project --python /usr/bin/python3
COPY src ./src
RUN --mount=from=astral/uv:0.11.6,source=/uv,target=/usr/local/bin/uv uv sync --frozen --no-dev --extra gpu --python /usr/bin/python3
ENV PATH=/app/.venv/bin:$PATH
ENTRYPOINT ["gymvision"]
