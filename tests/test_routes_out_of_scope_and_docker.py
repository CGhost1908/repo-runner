"""Fix #99: Kapsam disi depolar ve eksik Docker durumunda /api/run hata mesaji ve FAILED kaydi."""
import pytest

from backend.api import routes
from backend.services.env_manager import DOCKER_MISSING_MSG
from backend.services.stack_info import StackInfo
from tests.test_routes_pipeline import (  # noqa: F401 - pytest fixtures
    client,
    fake_clock,
    fake_env,
    fake_meta,
    fake_runner,
    no_real_spawn,
    pipeline_done,
    quiet_detector,
    registry,
)


@pytest.mark.parametrize(
    "framework, detected_files",
    [
        ("gae_platform", ["app.yaml (runtime: python27)"]),
        ("library", ["package.json (no start script)"]),
        ("cli", ["node_cli: package.json (bin=mytool)"]),
        ("browser_extension", ["browser_extension: manifest.json (manifest_version=3, permissions)"]),
        ("desktop", ["package.json (electron)"]),
    ],
)
def test_run_out_of_scope_frameworks_set_clear_error_and_failed_meta(
    client,
    tmp_path,
    monkeypatch,
    fake_runner,
    fake_meta,
    pipeline_done,
    framework,
    detected_files,
):
    stack = StackInfo(
        framework=framework,
        is_standard=True,
        install_command=None,
        run_command=None,
        has_dockerfile=False,
        detected_files=detected_files,
    )
    monkeypatch.setattr(routes.detector, "analyze", lambda repo_dir, port: stack)

    res = client.post("/api/run", json={"local_path": str(tmp_path), "port": 8801})
    assert res.status_code == 200
    run_id = res.json()["run_id"]
    pipeline_done(run_id)

    data = client.get(f"/api/status/{run_id}").json()
    assert data["status"] == "failed"
    assert data["error"]
    assert "Kapsam dışı" in data["error"]
    assert framework in data["error"]
    assert detected_files[0] in data["error"]
    assert any(detected_files[0] in line and "[ERROR]" in line for line in data["logs"])
    assert fake_runner.started == []
    assert [r["status"] for r in fake_meta] == ["FAILED"]


def test_run_non_out_of_scope_without_command_sets_default_error_and_failed_meta(
    client,
    tmp_path,
    monkeypatch,
    fake_runner,
    fake_meta,
    pipeline_done,
):
    stack = StackInfo(
        framework="python",
        is_standard=True,
        install_command=None,
        run_command=None,
        has_dockerfile=False,
        detected_files=["README.md"],
    )
    monkeypatch.setattr(routes.detector, "analyze", lambda repo_dir, port: stack)

    res = client.post("/api/run", json={"local_path": str(tmp_path), "port": 8802})
    assert res.status_code == 200
    run_id = res.json()["run_id"]
    pipeline_done(run_id)

    data = client.get(f"/api/status/{run_id}").json()
    assert data["status"] == "failed"
    assert data["error"] == "No executable launch command found."
    assert any("[ERROR] No executable launch command found." in line for line in data["logs"])
    assert fake_runner.started == []
    assert [r["status"] for r in fake_meta] == ["FAILED"]


def test_run_docker_missing_daemon_with_log_sets_error_and_failed_meta(
    client,
    tmp_path,
    monkeypatch,
    fake_runner,
    fake_meta,
    pipeline_done,
):
    stack = StackInfo(
        framework="docker",
        is_standard=True,
        install_command=None,
        run_command="docker run --rm -p 8803:8000 demo-img",
        has_dockerfile=True,
        detected_files=["Dockerfile"],
    )
    monkeypatch.setattr(routes.detector, "analyze", lambda repo_dir, port: stack)

    def missing_docker(log=None):
        if log:
            log(DOCKER_MISSING_MSG)
        return False

    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", missing_docker)

    res = client.post("/api/run", json={"local_path": str(tmp_path), "port": 8803})
    assert res.status_code == 200
    run_id = res.json()["run_id"]
    pipeline_done(run_id)

    data = client.get(f"/api/status/{run_id}").json()
    assert data["status"] == "failed"
    assert "Ortamsal: Docker" in data["error"]
    assert fake_runner.started == []
    assert [r["status"] for r in fake_meta] == ["FAILED"]


def test_run_docker_missing_daemon_without_log_uses_fallback_error_and_failed_meta(
    client,
    tmp_path,
    monkeypatch,
    fake_runner,
    fake_meta,
    pipeline_done,
):
    stack = StackInfo(
        framework="docker",
        is_standard=True,
        install_command=None,
        run_command="docker run --rm -p 8804:8000 demo-img",
        has_dockerfile=True,
        detected_files=["Dockerfile"],
    )
    monkeypatch.setattr(routes.detector, "analyze", lambda repo_dir, port: stack)
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda log=None: False)

    res = client.post("/api/run", json={"local_path": str(tmp_path), "port": 8804})
    assert res.status_code == 200
    run_id = res.json()["run_id"]
    pipeline_done(run_id)

    data = client.get(f"/api/status/{run_id}").json()
    assert data["status"] == "failed"
    assert "Ortamsal: Docker" in data["error"]
    assert fake_runner.started == []
    assert [r["status"] for r in fake_meta] == ["FAILED"]
