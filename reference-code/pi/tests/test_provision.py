import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

PI = Path(__file__).resolve().parents[1]
SCRIPTS = [PI / "provision.sh", PI / "files" / "gym-health", PI / "files" / "gym-kiosk"]
IPV4 = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
ALLOWED_IPS = {"0.0.0.0", "127.0.0.1"}


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_parse(script):
    subprocess.run(["bash", "-n", str(script)], check=True)


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_shellcheck(script):
    subprocess.run(["shellcheck", "-x", str(script)], check=True)


def test_every_file_provisioning_installs_exists():
    text = (PI / "provision.sh").read_text()
    paths = re.findall(r'"\$HERE/([^"$*]+)"', text)
    assert len(paths) >= 8
    for rel in paths:
        assert (PI / rel).exists(), rel


def test_services_run_as_the_gym_user_and_start_at_boot():
    for unit in ("gym-capture.service", "gym-kiosk.service"):
        text = (PI / "files" / unit).read_text()
        assert "User=@USER@" in text and "WantedBy=multi-user.target" in text


def test_provisioning_needs_the_server_address():
    result = subprocess.run(["bash", str(PI / "provision.sh")], capture_output=True, text=True)
    assert result.returncode == 2 and "--server-ip" in result.stderr


def test_no_lan_addresses_are_committed():
    for path in PI.rglob("*"):
        if path.is_file() and not any(
            p in path.parts for p in (".venv", "tests", "__pycache__", ".ruff_cache", ".pytest_cache")
        ):
            found = set(IPV4.findall(path.read_text(errors="ignore"))) - ALLOWED_IPS
            assert not found, f"{path}: {found}"


def test_the_capture_service_waits_for_the_clock_with_a_timeout():
    text = (PI / "files" / "gym-capture.service").read_text()
    assert "ExecStartPre=-/usr/bin/chronyc waitsync" in text and "TimeoutStartSec=" in text
    assert "time-sync.target" not in text  # chrony does not hold it back until synced: it would promise nothing


def test_the_box_chrony_snippet_has_a_subnet_placeholder():
    text = (PI / "box" / "chrony-gym-server.conf").read_text()
    assert "allow BOX_SUBNET" in text and not IPV4.search(text)


def test_the_kiosk_url_file_is_private():
    """It holds the API token (the dashboard URL's fragment)."""
    text = (PI / "provision.sh").read_text()
    assert 'install -m 600 "$HERE/files/kiosk.env.example" /etc/gym-app/kiosk.env' in text
    assert "chmod 600 /etc/gym-app/kiosk.env" in text
    example = (PI / "files" / "kiosk.env.example").read_text()
    assert "http://BOX_IP:8090/#token=" in example


def test_the_placeholder_no_longer_promises_m4():
    assert "M4" not in (PI / "files" / "kiosk" / "index.html").read_text()


def test_the_placeholder_repaints_once_a_minute():
    """A fast timer kept a Pi 4 core busy repainting a screen-sized clock; the fallback page shows HH:MM and wakes on
    the minute."""
    page = (PI / "files" / "kiosk" / "index.html").read_text()
    assert "setInterval" not in page and "requestAnimationFrame" not in page
    assert "60000 - (now % 60000)" in page


TOKEN = "f00d" * 16
DASHBOARD = f"http://192.0.2.10:8090/#token={TOKEN}"  # 192.0.2.0/24: a documentation address
FAKE_BROWSER = '#!/bin/sh\nprintf "%s\\n" "$@" > "$ARGV_OUT"\n'


def _kiosk(tmp_path: Path, url: str | None) -> tuple[list[str], subprocess.CompletedProcess]:
    """Run gym-kiosk with a fake Chromium that records its command line. The runtime directory is
    tmp_path/run/gym-kiosk (systemd's RuntimeDirectory=)."""
    browser = tmp_path / "chromium"
    browser.write_text(FAKE_BROWSER)
    browser.chmod(0o755)
    (tmp_path / "run").mkdir(exist_ok=True)
    env = {"PATH": os.environ["PATH"], "GYM_KIOSK_BROWSER": str(browser), "ARGV_OUT": str(tmp_path / "argv"),
           "RUNTIME_DIRECTORY": str(tmp_path / "run" / "gym-kiosk")}  # fmt: skip
    if url:
        env["GYM_KIOSK_URL"] = url
    result = subprocess.run(["sh", str(PI / "files" / "gym-kiosk")], env=env, capture_output=True, text=True)
    argv = (tmp_path / "argv").read_text().splitlines() if (tmp_path / "argv").exists() else []
    return argv, result


def test_the_token_never_reaches_chromiums_command_line(tmp_path):
    """`ps aux` shows every process's arguments to every user: Chromium opens a private launcher page instead."""
    argv, result = _kiosk(tmp_path, DASHBOARD)
    assert result.returncode == 0, result.stderr
    assert TOKEN not in "\n".join(argv) + result.stdout + result.stderr
    launcher = tmp_path / "run" / "gym-kiosk" / "launcher.html"
    assert argv[-1] == launcher.as_uri() and "--kiosk" in argv
    assert stat.S_IMODE(launcher.stat().st_mode) == 0o600
    assert stat.S_IMODE(launcher.parent.stat().st_mode) == 0o700
    assert f'"{DASHBOARD}"' in launcher.read_text()


def test_the_service_gives_the_launcher_a_private_runtime_directory():
    text = (PI / "files" / "gym-kiosk.service").read_text()
    assert "RuntimeDirectory=gym-kiosk" in text and "RuntimeDirectoryMode=0700" in text


def test_the_launcher_is_rewritten_private_even_if_an_old_one_was_not(tmp_path):
    old = tmp_path / "run" / "gym-kiosk" / "launcher.html"
    old.parent.mkdir(parents=True)
    old.write_text("old")
    old.chmod(0o644)
    old.parent.chmod(0o755)
    _kiosk(tmp_path, DASHBOARD)
    assert stat.S_IMODE(old.stat().st_mode) == 0o600 and stat.S_IMODE(old.parent.stat().st_mode) == 0o700
    assert TOKEN in old.read_text()


def test_a_local_page_opens_directly(tmp_path):
    argv, result = _kiosk(tmp_path, None)
    assert result.returncode == 0, result.stderr
    assert argv[-1] == "file:///opt/gym-app/kiosk/index.html"
    assert not (tmp_path / "run" / "gym-kiosk" / "launcher.html").exists()


UNSAFE_URLS = ['http://h:8090/#token=a"+alert(1)+"', "http://h:8090/#token=a</script>", "javascript:x"]


@pytest.mark.parametrize("url", UNSAFE_URLS)
def test_a_url_the_launcher_cannot_hold_safely_shows_the_placeholder(tmp_path, url):
    argv, result = _kiosk(tmp_path, url)
    assert result.returncode == 0, result.stderr
    assert argv[-1] == "file:///opt/gym-app/kiosk/index.html"
    assert "GYM_KIOSK_URL" in result.stderr and url not in result.stderr
    assert not (tmp_path / "run" / "gym-kiosk" / "launcher.html").exists()


def test_the_launcher_polls_calmly(tmp_path):
    """The Pi 4 renders it: a timer every few seconds, no busy loop, no animation."""
    _kiosk(tmp_path, DASHBOARD)
    page = (tmp_path / "run" / "gym-kiosk" / "launcher.html").read_text()
    assert "setInterval" not in page and "requestAnimationFrame" not in page
    assert "animation" not in page and "transition" not in page
    assert "/healthz" in page and "location.replace(" in page


NODE_HARNESS = r"""
const page = require("fs").readFileSync(process.argv[2], "utf8");
const script = page.split("<script>")[1].split("</script>")[0];
const timers = [];
const fetched = [];
let answers = 0;
const env = {
  setTimeout: (f, ms) => { timers.push({ f, ms }); return timers.length; },
  clearTimeout: () => {},
  AbortController,
  URL,
  document: { getElementById: () => ({}) },
  fetch: (url, opts) => {
    fetched.push({ url, mode: opts.mode, timed: Boolean(opts.signal) });
    return ++answers <= 2 ? Promise.reject(new TypeError("down")) : Promise.resolve({ ok: false, status: 503 });
  },
  location: { replace: (u) => { env.replaced = u; } },
};
(async () => {
  new Function(...Object.keys(env), script)(...Object.values(env));
  for (let i = 0; i < 20 && !env.replaced; i++) {
    await new Promise((r) => setImmediate(r));
    const polls = timers.filter((t) => t.ms >= 2000 && t.ms <= 5000 && !t.done);
    const next = polls.find((t) => !t.abort);
    if (next) { next.done = true; next.f(); }
  }
  console.log(JSON.stringify({ fetched, replaced: env.replaced || null, delays: timers.map((t) => t.ms) }));
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_launcher_waits_for_core_then_opens_the_dashboard(tmp_path):
    """Core down at the Pi's boot: the launcher polls /healthz (each try with a timeout) until core answers, then
    replaces itself with the dashboard, instead of Chromium's error page."""
    _kiosk(tmp_path, DASHBOARD)
    harness = tmp_path / "harness.js"
    harness.write_text(NODE_HARNESS)
    page = tmp_path / "run" / "gym-kiosk" / "launcher.html"
    out = subprocess.run(["node", str(harness), str(page)], capture_output=True, text=True, check=True)
    result = json.loads(out.stdout)
    assert [f["url"] for f in result["fetched"]] == ["http://192.0.2.10:8090/healthz"] * 3
    assert all(f["mode"] == "no-cors" and f["timed"] for f in result["fetched"])
    assert result["replaced"] == DASHBOARD  # any answer will do, even a 503: core is up


def test_the_display_sleep_service_is_provisioned():
    text = (PI / "provision.sh").read_text()
    assert re.search(r"apt-get install[^\n]*\\\n[^\n]*\bwlr-randr\b", text)
    assert "wlopm" not in text  # cage 0.3.1 has no wlr-output-power-management-v1
    assert '[[ -f /etc/gym-app/display.env ]] || install -m 644 "$HERE/files/display.env.example"' in text
    assert 'render "$HERE/files/gym-display.service" /etc/systemd/system/gym-display.service 644' in text
    assert re.search(r"systemctl enable [^\n]*gym-display\.service", text)
    assert re.search(r"systemctl restart [^\n]*gym-display\.service", text)


def test_gym_health_checks_the_display_service():
    assert re.search(r"for unit in [^\n]*\bgym-display\b", (PI / "files" / "gym-health").read_text())


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_script_lines_fit_120_columns(script):
    long = [i for i, line in enumerate(script.read_text().splitlines(), 1) if len(line) > 120]
    assert long == []
