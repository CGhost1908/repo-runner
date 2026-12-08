"""Fix #84: disk dolu ipucu kurulum ve surec cikisi yollarinda (disk -> OOM -> usage onceligi).

Ag, docker, gercek surec yok: /run testleri test_routes_pipeline sahtelerini kullanir.
"""
import pytest

from backend.api import routes
from backend.services.env_classify import DISK_HINT, classify_disk
from backend.services.oom_classify import classify_oom, pick_exit_hint, pick_install_hint
from backend.services.repo_manager import DISK_FULL_MESSAGE, classify_disk_error
from tests.test_routes_pipeline import (  # noqa: F401  (pytest fixture'lari ad ile bulur)
    _fastapi_repo, client, fake_clock, fake_env, fake_meta, fake_runner, no_real_spawn, pipeline_done,
    quiet_detector, registry,
)

EXPECTED = ("Ortamsal (disk): disk alanı yetersiz (No space left on device); çalışma klasörünün / "
            "Docker veri klasörünün bulunduğu sürücüde yer açıp tekrar deneyin.")


# ---------------------------------------------------------------- classify_disk

@pytest.mark.parametrize("line", [
    "OSError: [Errno 28] No space left on device",  # pip
    "npm ERR! ENOSPC: no space left on device, write",  # npm
    "There is not enough space on the disk.",  # Windows / dotnet restore
    "failed to register layer: Error processing tar file(exit status 1): write /usr/lib/x: "
    "no space left on device",  # docker build
])
def test_classify_disk_matches_tool_disk_full_lines(line):
    assert classify_disk(["Collecting foo", line, "ERROR: failed"]) == EXPECTED
    assert DISK_HINT == EXPECTED


def test_classify_disk_ignores_oom_usage_and_plain_disk_words():
    assert classify_disk(["sh: line 1: 42 Killed", "MemoryError", "usage: app [-h] --config FILE"]) is None
    assert classify_disk(["Checking disk space...", "free space: 12 GB", "disk cache warm"]) is None


def test_classify_disk_only_scans_last_40_lines():
    lines = ["OSError: [Errno 28] No space left on device"] + [f"line {i}" for i in range(40)]
    assert classify_disk(lines) is None
    assert classify_disk(lines[-40:] + [lines[0]]) == EXPECTED


def test_pick_exit_hint_disk_wins_over_oom_and_usage():
    lines = ["JavaScript heap out of memory", "ENOSPC: no space left on device, write", "usage: x --port N"]
    assert pick_exit_hint(lines, exit_code=137) == EXPECTED
    assert pick_install_hint(lines) == EXPECTED


def test_pick_exit_hint_oom_only_unchanged():
    lines = ["<--- Last few GCs --->", "FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap"]
    assert pick_exit_hint(lines, exit_code=134) == classify_oom(lines, 134)
    assert pick_exit_hint(lines, exit_code=134).startswith("Ortamsal (bellek)")


def test_fix83_clone_message_unchanged_via_shared_markers():
    assert classify_disk_error("fatal: write error: No space left on device") == DISK_FULL_MESSAGE
    assert classify_disk_error("error: disk full") == DISK_FULL_MESSAGE
    assert DISK_FULL_MESSAGE.startswith("Ortamsal: disk alanı yetersiz")


# ---------------------------------------------------------------- /run API

def _failing_install(monkeypatch, calls):
    def install_dependencies(path, cmd, log=None, run_id=None):
        calls.append(cmd)
        if log:
            log("npm ERR! code ENOSPC")
            log("npm ERR! ENOSPC: no space left on device, write")
        return False

    monkeypatch.setattr(routes.env_manager, "install_dependencies", install_dependencies)


def _hints(logs):
    return [ln for ln in logs if "[HINT]" in ln]


def test_run_single_service_install_disk_full_logs_disk_hint(client, tmp_path, monkeypatch, fake_runner,
                                                            fake_meta, pipeline_done):
    calls: list = []
    _failing_install(monkeypatch, calls)
    repo = _fastapi_repo(tmp_path)
    run_id = client.post("/api/run", json={"local_path": str(repo), "port": 8781}).json()["run_id"]
    pipeline_done(run_id)

    data = client.get(f"/api/status/{run_id}").json()
    assert data["status"] == "failed" and calls
    hints = _hints(data["logs"])
    assert len(hints) == 1 and "Ortamsal (disk)" in hints[0]
    assert fake_runner.started == []
    assert [r["status"] for r in fake_meta] == ["FAILED"]


def test_run_multi_service_install_disk_full_hint_and_failed_record(client, tmp_path, monkeypatch, fake_runner,
                                                                   fake_meta, pipeline_done):
    calls: list = []
    _failing_install(monkeypatch, calls)
    repo = _fastapi_repo(tmp_path)
    (repo / "web").mkdir()
    services = [
        {"id": "api", "role": "backend", "name": "api", "framework": "fastapi", "working_dir": ".",
         "install_command": "npm ci", "run_command": "npm start", "port": 8782, "enabled": True},
        {"id": "web", "role": "frontend", "name": "web", "framework": "node", "working_dir": "web",
         "install_command": "npm ci", "run_command": "npm start", "port": 8783, "enabled": True},
    ]
    res = client.post("/api/run", json={"local_path": str(repo), "port": 8782, "services": services})
    run_id = res.json()["run_id"]
    pipeline_done(run_id)

    data = client.get(f"/api/status/{run_id}").json()
    assert data["status"] == "failed"
    assert calls == ["npm ci"]  # ilk serviste durur
    hints = _hints(data["logs"])
    assert len(hints) == 1 and "Ortamsal (disk)" in hints[0]
    assert fake_runner.started == []
    assert [(r["status"], r["dir"]) for r in fake_meta] == [("FAILED", repo.resolve())]


def test_run_multi_service_install_failure_without_disk_has_no_hint(client, tmp_path, monkeypatch, fake_meta,
                                                                   pipeline_done):
    """Disk/OOM deseni yoksa [HINT] yok; yalniz FAILED kaydi eklenir."""
    def install_dependencies(path, cmd, log=None, run_id=None):
        if log:
            log("npm ERR! 404 Not Found")
        return False

    monkeypatch.setattr(routes.env_manager, "install_dependencies", install_dependencies)
    repo = _fastapi_repo(tmp_path)
    services = [
        {"id": "api", "role": "backend", "name": "api", "working_dir": ".", "install_command": "npm ci",
         "run_command": "npm start", "port": 8784},
        {"id": "web", "role": "frontend", "name": "web", "working_dir": ".", "install_command": "npm ci",
         "run_command": "npm start", "port": 8785},
    ]
    run_id = client.post("/api/run", json={"local_path": str(repo), "port": 8784,
                                           "services": services}).json()["run_id"]
    pipeline_done(run_id)
    data = client.get(f"/api/status/{run_id}").json()
    assert data["status"] == "failed" and _hints(data["logs"]) == []
    assert [r["status"] for r in fake_meta] == ["FAILED"]
