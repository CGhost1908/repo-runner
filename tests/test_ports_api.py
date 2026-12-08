"""API tests for backend/api/ports.py (classification, matching, check, free)."""
import pytest
from fastapi.testclient import TestClient

from backend.api import ports as ports_module
from backend.main import app
from backend.models import StatusEnum


@pytest.fixture(autouse=True)
def isolated_ports_env(monkeypatch, tmp_path):
    """Stub process_runner/settings and clear active_runs around every test."""
    monkeypatch.setattr(ports_module.settings, "workspace_dir", tmp_path)
    monkeypatch.setattr(ports_module.process_runner, "list_active_ports", lambda start=3000, end=9999: [])
    monkeypatch.setattr(
        ports_module.process_runner,
        "inspect_port",
        lambda port: {"port": port, "in_use": False, "pids": [], "processes": [], "suggested_free_port": 8000},
    )
    monkeypatch.setattr(ports_module.process_runner, "free_port", lambda port: [])
    monkeypatch.setattr(ports_module.process_runner, "stop", lambda run_id: None)
    ports_module.active_runs.clear()
    try:
        yield tmp_path
    finally:
        ports_module.active_runs.clear()


def _proc(port: int, process_name: str = "app.exe", pid: int = 12345, command_line: str = "", executable_path: str = ""):
    return {
        "port": port,
        "pid": pid,
        "process_name": process_name,
        "address": f"0.0.0.0:{port}",
        "command_line": command_line,
        "executable_path": executable_path,
    }


def test_get_ports_labels_7000_and_7001_as_system(monkeypatch):
    monkeypatch.setattr(
        ports_module.process_runner,
        "list_active_ports",
        lambda start=3000, end=9999: [
            _proc(7000, "node.exe", pid=1001),
            _proc(7001, "python.exe", pid=1002),
        ],
    )
    with TestClient(app) as client:
        res = client.get("/api/ports")
    assert res.status_code == 200
    data = res.json()
    by_port = {item["port"]: item for item in data["ports"]}
    assert set(by_port.keys()) == {7000, 7001}
    assert by_port[7000]["category"] == "system"
    assert by_port[7000]["label"] == "Repo Runner Frontend (Protected)"
    assert by_port[7000]["is_managed"] is False
    assert by_port[7001]["category"] == "system"
    assert by_port[7001]["label"] == "Repo Runner Backend API (Protected)"
    assert by_port[7001]["is_managed"] is False
    assert data["active_ports_count"] == 2
    assert data["running_repos_count"] == 0


def test_get_ports_active_run_running_single_port(monkeypatch, tmp_path):
    repo_dir = tmp_path / "demo-repo"
    repo_dir.mkdir()
    ports_module.active_runs["run-1"] = {
        "status": StatusEnum.RUNNING,
        "target_dir": str(repo_dir),
        "port": 8010,
        "framework": "fastapi",
    }
    monkeypatch.setattr(
        ports_module.process_runner,
        "list_active_ports",
        lambda start=3000, end=9999: [_proc(8010, "python.exe", pid=2001)],
    )
    with TestClient(app) as client:
        res = client.get("/api/ports")
    assert res.status_code == 200
    data = res.json()
    assert data["running_repos_count"] == 1
    repo_item = data["running_repos"][0]
    assert repo_item["port"] == 8010
    assert repo_item["category"] == "repo"
    assert repo_item["is_managed"] is True
    assert repo_item["run_id"] == "run-1"
    assert repo_item["workspace_id"] == "demo-repo"
    assert repo_item["framework"] == "fastapi"
    assert repo_item["label"] == "Running Repo: demo-repo"


def test_get_ports_active_run_installing_multi_ports(monkeypatch, tmp_path):
    repo_dir = tmp_path / "multi-repo"
    repo_dir.mkdir()
    ports_module.active_runs["run-multi"] = {
        "status": StatusEnum.INSTALLING,
        "target_dir": str(repo_dir),
        "ports": [8011, 8012],
        "framework": "nextjs",
    }
    monkeypatch.setattr(
        ports_module.process_runner,
        "list_active_ports",
        lambda start=3000, end=9999: [
            _proc(8011, "node.exe", pid=2011),
            _proc(8012, "node.exe", pid=2012),
        ],
    )
    with TestClient(app) as client:
        res = client.get("/api/ports")
    assert res.status_code == 200
    data = res.json()
    assert data["running_repos_count"] == 2
    assert {r["port"] for r in data["running_repos"]} == {8011, 8012}
    for item in data["running_repos"]:
        assert item["category"] == "repo"
        assert item["is_managed"] is True
        assert item["run_id"] == "run-multi"


def test_get_ports_stopped_active_run_not_matched_as_repo(monkeypatch, tmp_path):
    repo_dir = tmp_path / "stopped-repo"
    repo_dir.mkdir()
    ports_module.active_runs["run-stopped"] = {
        "status": StatusEnum.STOPPED,
        "target_dir": str(repo_dir),
        "port": 8020,
    }
    monkeypatch.setattr(
        ports_module.process_runner,
        "list_active_ports",
        lambda start=3000, end=9999: [_proc(8020, "python.exe", pid=2020)],
    )
    with TestClient(app) as client:
        res = client.get("/api/ports")
    assert res.status_code == 200
    data = res.json()
    assert data["running_repos_count"] == 0
    assert data["ports"][0]["category"] == "external"
    assert data["ports"][0]["is_managed"] is False


def test_get_ports_workspace_match_via_command_line(monkeypatch, tmp_path):
    ws_dir = tmp_path / "ws-cmd-app"
    ws_dir.mkdir()
    cmd = f"python {ws_dir / 'app.py'} --port 8030"
    monkeypatch.setattr(
        ports_module.process_runner,
        "list_active_ports",
        lambda start=3000, end=9999: [_proc(8030, "python.exe", pid=3030, command_line=cmd)],
    )
    with TestClient(app) as client:
        res = client.get("/api/ports")
    assert res.status_code == 200
    data = res.json()
    assert data["running_repos_count"] == 1
    item = data["running_repos"][0]
    assert item["category"] == "repo"
    assert item["is_managed"] is True
    assert item["workspace_id"] == "ws-cmd-app"
    assert item["label"] == "Running Repo: ws-cmd-app"


def test_get_ports_workspace_match_via_executable_path(monkeypatch, tmp_path):
    ws_dir = tmp_path / "ws-exec-app"
    venv_scripts = ws_dir / ".venv" / "Scripts"
    venv_scripts.mkdir(parents=True)
    exe_path = str(venv_scripts / "python.exe")
    monkeypatch.setattr(
        ports_module.process_runner,
        "list_active_ports",
        lambda start=3000, end=9999: [_proc(8031, "python.exe", pid=3031, executable_path=exe_path)],
    )
    with TestClient(app) as client:
        res = client.get("/api/ports")
    assert res.status_code == 200
    data = res.json()
    assert data["running_repos_count"] == 1
    item = data["running_repos"][0]
    assert item["category"] == "repo"
    assert item["is_managed"] is True
    assert item["workspace_id"] == "ws-exec-app"


@pytest.mark.parametrize("proc_name", ["svchost.exe", "spotify.exe"])
def test_get_ports_os_background_protected_and_filtered_from_dev_ports(monkeypatch, proc_name):
    monkeypatch.setattr(
        ports_module.process_runner,
        "list_active_ports",
        lambda start=3000, end=9999: [_proc(5050, proc_name, pid=4001)],
    )
    with TestClient(app) as client:
        res = client.get("/api/ports")
    assert res.status_code == 200
    data = res.json()
    assert data["ports"] == []
    assert data["active_ports_count"] == 0
    assert len(data["all_ports"]) == 1
    item = data["all_ports"][0]
    assert item["category"] == "os_background"
    assert item["is_protected"] is True
    assert item["label"] == "OS / Desktop Background Service"


@pytest.mark.parametrize("proc_name,port", [("node.exe", 5500), ("python.exe", 6000)])
def test_get_ports_external_dev_server_classification(monkeypatch, proc_name, port):
    monkeypatch.setattr(
        ports_module.process_runner,
        "list_active_ports",
        lambda start=3000, end=9999: [_proc(port, proc_name, pid=5001)],
    )
    with TestClient(app) as client:
        res = client.get("/api/ports")
    assert res.status_code == 200
    data = res.json()
    assert data["active_ports_count"] == 1
    item = data["ports"][0]
    assert item["category"] == "external"
    assert item["label"] == "External Dev Server"
    assert item["is_managed"] is False


def test_get_ports_unknown_background_process_is_os_background(monkeypatch):
    monkeypatch.setattr(
        ports_module.process_runner,
        "list_active_ports",
        lambda start=3000, end=9999: [_proc(6123, "unknown_helper.exe", pid=6001)],
    )
    with TestClient(app) as client:
        res = client.get("/api/ports")
    assert res.status_code == 200
    data = res.json()
    assert data["ports"] == []
    assert len(data["all_ports"]) == 1
    item = data["all_ports"][0]
    assert item["category"] == "os_background"
    assert item["label"] == "Local Background Process"


def test_get_ports_suggested_free_port_skips_8000_and_8001(monkeypatch):
    monkeypatch.setattr(
        ports_module.process_runner,
        "list_active_ports",
        lambda start=3000, end=9999: [
            _proc(8000, "python.exe", pid=7001),
            _proc(8001, "node.exe", pid=7002),
        ],
    )
    with TestClient(app) as client:
        res = client.get("/api/ports")
    assert res.status_code == 200
    assert res.json()["suggested_free_port"] == 8002


def test_get_ports_suggested_free_port_defaults_to_8000():
    with TestClient(app) as client:
        res = client.get("/api/ports")
    assert res.status_code == 200
    assert res.json()["suggested_free_port"] == 8000


@pytest.mark.parametrize(
    "port,expected_label",
    [
        (7000, "Repo Runner Frontend (Protected)"),
        (7001, "Repo Runner Backend API (Protected)"),
        (8080, "Local Process"),
    ],
)
def test_check_port_status_labels(monkeypatch, port, expected_label):
    inspected = []

    def fake_inspect(p: int):
        inspected.append(p)
        return {"port": p, "in_use": True, "pids": [9001], "processes": [], "suggested_free_port": 8000}

    monkeypatch.setattr(ports_module.process_runner, "inspect_port", fake_inspect)
    with TestClient(app) as client:
        res = client.get(f"/api/ports/check/{port}")
    assert res.status_code == 200
    data = res.json()
    assert inspected == [port]
    assert data["port"] == port
    assert data["label"] == expected_label


@pytest.mark.parametrize("port", [7000, 7001, 80, 7099])
def test_free_port_protected_returns_400_and_never_calls_free_port(monkeypatch, port):
    free_calls = []
    stop_calls = []
    monkeypatch.setattr(ports_module.process_runner, "free_port", lambda p: free_calls.append(p) or [])
    monkeypatch.setattr(ports_module.process_runner, "stop", lambda r_id: stop_calls.append(r_id))
    with TestClient(app) as client:
        res = client.post(f"/api/ports/free/{port}")
    assert res.status_code == 400
    assert res.json()["detail"]
    assert free_calls == []
    assert stop_calls == []


def test_free_port_stops_matching_running_run_and_preserves_other_runs(monkeypatch):
    stop_calls = []
    free_calls = []
    ports_module.active_runs["run-target"] = {
        "status": StatusEnum.RUNNING,
        "port": 8123,
        "is_healthy": True,
    }
    ports_module.active_runs["run-other"] = {
        "status": StatusEnum.RUNNING,
        "port": 8124,
        "is_healthy": True,
    }
    monkeypatch.setattr(ports_module.process_runner, "stop", lambda r_id: stop_calls.append(r_id))
    monkeypatch.setattr(
        ports_module.process_runner,
        "free_port",
        lambda p: free_calls.append(p) or [55123],
    )

    with TestClient(app) as client:
        res = client.post("/api/ports/free/8123")
    assert res.status_code == 200
    assert res.json() == {"status": "freed", "port": 8123, "killed_pids": [55123]}
    assert stop_calls == ["run-target"]
    assert free_calls == [8123]
    assert ports_module.active_runs["run-target"]["status"] == StatusEnum.STOPPED
    assert ports_module.active_runs["run-target"]["is_healthy"] is False
    assert ports_module.active_runs["run-other"]["status"] == StatusEnum.RUNNING
    assert ports_module.active_runs["run-other"]["is_healthy"] is True


def test_free_port_stops_multi_port_installing_run(monkeypatch):
    stop_calls = []
    ports_module.active_runs["run-multi"] = {
        "status": StatusEnum.INSTALLING,
        "ports": [8125, 8126],
        "is_healthy": True,
    }
    monkeypatch.setattr(ports_module.process_runner, "stop", lambda r_id: stop_calls.append(r_id))
    monkeypatch.setattr(ports_module.process_runner, "free_port", lambda p: [55126])

    with TestClient(app) as client:
        res = client.post("/api/ports/free/8126")
    assert res.status_code == 200
    assert res.json() == {"status": "freed", "port": 8126, "killed_pids": [55126]}
    assert stop_calls == ["run-multi"]
    assert ports_module.active_runs["run-multi"]["status"] == StatusEnum.STOPPED
    assert ports_module.active_runs["run-multi"]["is_healthy"] is False
