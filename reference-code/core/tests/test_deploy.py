"""Static checks of the deployment files: no secrets or LAN addresses in the repo, loopback-only internals, data
where the user decided (Postgres on the NVMe, everything else and the backups on the HDD)."""

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
DEPLOY = REPO / "deploy"
IPV4 = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
ALLOWED_IPS = {"0.0.0.0", "127.0.0.1"}
VAR = re.compile(r"\$\{(\w+)")
PG_DATA = ("/fast/gym-app/postgres", "/var/lib/postgresql/data")  # the one directory on the NVMe (user decision A)


class _ComposeLoader(yaml.SafeLoader):
    pass


_ComposeLoader.add_constructor("!reset", lambda loader, node: None)


def _compose(name: str) -> dict:
    return yaml.load((DEPLOY / name).read_text(), Loader=_ComposeLoader)


def _binds(service: dict) -> list[tuple[str, str, bool | None]]:
    """(source, target, create_host_path) of each mount: short syntax (always creates a missing source) or long."""
    out = []
    for v in service.get("volumes", []):
        if isinstance(v, str):
            source, target = v.split(":")[:2]
            out.append((source, target, True))
        else:
            assert v["type"] == "bind", v
            out.append((v["source"], v["target"], v.get("bind", {}).get("create_host_path")))
    return out


def _env_example() -> dict[str, str]:
    lines = (DEPLOY / ".env.example").read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))


@pytest.mark.parametrize("folder", ["deploy", "core/src", "core/Dockerfile", "dashboard/src", "dashboard/index.html"])
def test_no_lan_addresses_are_committed(folder):
    root = REPO / folder
    for path in [root] if root.is_file() else root.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            found = set(IPV4.findall(path.read_text(errors="ignore"))) - ALLOWED_IPS
            assert not found, f"{path}: {found}"


def test_secrets_are_not_in_the_example_env():
    env = _env_example()
    for key in ("GYM_API_TOKEN", "GYM_DB_PASSWORD"):
        assert env[key] == "", key


def test_the_real_env_file_is_never_committed():
    result = subprocess.run(["git", "check-ignore", "-q", "deploy/.env"], cwd=REPO)
    assert result.returncode == 0, "deploy/.env must be git-ignored"
    result = subprocess.run(["git", "check-ignore", "-q", "deploy/.env.example"], cwd=REPO)
    assert result.returncode == 1, "deploy/.env.example must be committed"


def test_every_compose_variable_is_documented():
    used = set(VAR.findall((DEPLOY / "compose.yaml").read_text() + (DEPLOY / "compose.sim.yaml").read_text()))
    assert used <= set(_env_example()), used - set(_env_example())


def test_internals_listen_on_loopback_and_data_lives_where_decided():
    services = _compose("compose.yaml")["services"]
    assert set(services) == {"db", "core", "vision", "backup", "tv"}  # tv: only with COMPOSE_PROFILES=tv
    assert services["db"]["ports"] == ["127.0.0.1:${GYM_DB_PORT:-5433}:5432"]
    assert services["core"]["network_mode"] == "host" and services["vision"]["network_mode"] == "host"
    assert "--control-host 127.0.0.1" in services["vision"]["command"][0]
    assert "--clips /data/gym-app/recordings" in services["vision"]["command"][0]
    for name, service in services.items():
        assert service["user"].startswith("${GYM_UID"), name
        named = [b for b in _binds(service) if not b[0].startswith(("/", "./"))]
        assert named == [], name  # bind mounts only: no Docker volumes
    on_fast = [(name, b[:2]) for name, s in services.items() for b in _binds(s) if b[0].startswith("/fast")]
    assert on_fast == [("db", PG_DATA)]  # Postgres's data directory is the only thing on the NVMe
    assert _binds(services["db"])[0][:2] == PG_DATA
    assert _binds(services["backup"])[0][:2] == ("/data/gym-app/backups", "/backups")  # the HDD: a different disk
    assert "volumes" not in _compose("compose.yaml")  # nothing hidden in Docker's own storage


def test_a_missing_disk_fails_loudly_instead_of_filling_the_root_disk():
    """After a reboot where /data or /fast did not mount, Docker would create the missing source directories (root's,
    on the root disk) and the containers would write there. Long syntax with create_host_path: false makes the
    container fail to start instead."""
    services = _compose("compose.yaml")["services"]
    disk_binds = [(name, b) for name, s in services.items() for b in _binds(s) if b[0].startswith(("/data", "/fast"))]
    assert {name for name, _ in disk_binds} == {"db", "core", "vision", "backup", "tv"}
    for name, (source, _, create) in disk_binds:
        assert create is False, (name, source)


def test_every_service_comes_back_after_a_reboot():
    for name, service in _compose("compose.yaml")["services"].items():
        assert service["restart"] == "unless-stopped", name


def test_vision_args_are_plain_flags_split_on_spaces(tmp_path):
    """GYM_VISION_ARGS is word-split by the entrypoint's sh: globbing is off and quotes are refused, so what .env
    says is exactly what gymvision gets."""
    script = _compose("compose.yaml")["services"]["vision"]["command"][0].replace("$$", "$")
    script = script.replace("exec gymvision live", "exec printf '%s\\n'")
    env = {"PATH": os.environ["PATH"], "GYM_SIDE_DEVICE": "/dev/video9", "GYM_PORT": "8090", "GYM_VISION_PORT": "8091"}
    (tmp_path / "a-file").write_text("")

    def run(args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["sh", "-c", script], env={**env, "GYM_VISION_ARGS": args}, cwd=tmp_path,
                              capture_output=True, text=True)  # fmt: skip

    out = run("--side-rotate 90  --side-spot 0.5,0.71 *")
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines()[-5:] == ["--side-rotate", "90", "--side-spot", "0.5,0.71", "*"]
    assert "listen:5800" in out.stdout.splitlines()  # no front webcam: the Pi's link
    env["GYM_FRONT_DEVICE"] = "/dev/video8"
    assert "v4l2:/dev/video8" in run("").stdout.splitlines() and "listen:5800" not in run("").stdout
    assert "--record" not in run("").stdout.splitlines()  # whole workouts are recorded only when asked for
    env["GYM_RECORD_WORKOUTS"] = "/data/gym-app/recordings/workouts"
    lines = run("--side-rotate 90").stdout.splitlines()
    assert lines[-4:] == ["--record", "/data/gym-app/recordings/workouts", "--side-rotate", "90"]
    refused = run('--side-controls "auto_exposure=1"')
    assert refused.returncode == 2 and "GYM_VISION_ARGS" in refused.stderr


def test_a_webcam_path_may_have_colons():
    """/dev/v4l/by-path names (the only stable ones for two equal webcams) have colons: the short "host:container"
    form would split on them."""
    devices = _compose("compose.yaml")["services"]["vision"]["devices"]
    assert [d["source"] for d in devices] == ["${GYM_SIDE_DEVICE:-/dev/null}", "${GYM_FRONT_DEVICE:-/dev/null}"]
    assert all(set(d) == {"source", "target", "permissions"} for d in devices)


def test_the_simulated_stack_drops_the_camera_devices():
    vision = _compose("compose.sim.yaml")["services"]["vision"]
    assert vision["devices"] is None and "--simulate --sim-loop --mode off" in vision["command"][0]


LOGGING = {"driver": "local", "options": {"max-size": "10m", "max-file": "3"}}


def test_every_container_rotates_its_logs():
    """Docker keeps container logs under its root on /fast, the NVMe shared with training: at most 3 x 10 MB each."""
    compose = _compose("compose.yaml")
    assert compose["x-logging"] == LOGGING
    for name, service in compose["services"].items():
        assert service.get("logging") == LOGGING, name
    sim = _compose("compose.sim.yaml")["services"]
    for name, service in sim.items():  # overrides only: they keep compose.yaml's logging
        assert name in compose["services"] and "logging" not in service, name


def test_the_core_image_does_not_run_as_root():
    """Compose runs core as GYM_UID:GYM_GID; the image's own default (docker run without compose) is the box user's
    usual uid, never root."""
    text = (REPO / "core" / "Dockerfile").read_text()
    final = text.rsplit("\nFROM ", 1)[1]
    users = re.findall(r"^USER (\S+)$", final, re.M)
    assert users == ["1000:1000"]
    assert final.index("USER ") > final.index("uv sync --frozen --no-dev --python")  # after everything root does


UV_MOUNT = "RUN --mount=from=astral/uv:0.11.6,source=/uv,target=/usr/local/bin/uv uv sync "


@pytest.mark.parametrize("dockerfile", ["core/Dockerfile", "vision/Dockerfile"])
def test_uv_is_mounted_for_the_build_and_not_left_in_the_image(dockerfile):
    """uv (about 58 MB) only installs the locked dependencies: each `uv sync` mounts it for that step, and the image
    keeps none (the box's Docker disk is nearly full). Nothing runs uv at run time: the entrypoints are the venv's."""
    final = (REPO / dockerfile).read_text().rsplit("\nFROM ", 1)[1]
    assert "astral/uv" not in "".join(re.findall(r"^COPY .*$", final, re.M))
    syncs = re.findall(r"^RUN .*\buv sync .*$", final, re.M)
    assert len(syncs) == 2 and all(line.startswith(UV_MOUNT) for line in syncs), syncs


def test_visions_vram_cap_defaults_to_1_gb_per_process_everywhere():
    """One vision process per camera, each capped at GYM_VISION_GPU_MEM_GB: the default must keep two cameras inside
    the 2-3 GB gym budget (the balanced models use about 0.7 GB per process)."""
    vision = _compose("compose.yaml")["services"]["vision"]
    assert vision["environment"]["GYM_VISION_GPU_MEM_GB"] == "${GYM_VISION_GPU_MEM_GB:-1}"
    assert _env_example()["GYM_VISION_GPU_MEM_GB"] == "1"
    pose = (REPO / "vision" / "src" / "gymvision" / "pose.py").read_text()
    assert re.search(r"^GPU_MEM_GB_DEFAULT = 1\.0\b", pose, re.M)


def test_core_can_delete_a_sets_clips():
    core = _compose("compose.yaml")["services"]["core"]
    assert ("/data/gym-app/recordings", "/data/gym-app/recordings") in [b[:2] for b in _binds(core)]
    assert core["environment"]["GYM_RECORDINGS_DIR"] == "/data/gym-app/recordings"
