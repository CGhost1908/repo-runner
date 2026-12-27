"""routes.py yardimci fonksiyonlari ve yasam dongusu uc noktalari icin hizli, agsiz, surecsiz testler.

Uretim koduna dokunulmaz; tum yan etkiler (process_runner, env_manager, ProjectMetaManager,
subprocess, webbrowser) monkeypatch ile sahtelenir.
"""
import os
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.api import routes
from backend.main import app
from backend.models import StatusEnum
from backend.services.stack_info import StackInfo
from backend.services import node_pm
from backend.services import process_runner as process_runner_module
from backend.services.env_manager import EnvManager


# ---------------------------------------------------------------- ortak sahteler

class _FakeProc:
    _pid = 50000

    def __init__(self, cmd=None, cwd=None):
        _FakeProc._pid += 1
        self.pid = _FakeProc._pid
        self.returncode = None
        self.cmd = cmd
        self.cwd = cwd

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = -15

    def kill(self):
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


class _FakeRunner:
    def __init__(self, healthy=True, discovered_ports=None, busy_ports=None):
        self.healthy = healthy
        self.discovered_ports = list(discovered_ports or [])
        self.busy_ports = set(busy_ports or [])
        self.started: list[dict] = []
        self.stopped: list[str] = []
        self.health_checks: list[tuple[int, float, str | None]] = []
        self.freed: list[int] = []
        self.processes: dict[str, _FakeProc] = {}

    def start(self, run_id, cmd, cwd, log_cb=None, extra_env=None):
        proc = _FakeProc(list(cmd), Path(cwd))
        self.started.append({
            "run_id": run_id,
            "cmd": list(cmd),
            "cwd": Path(cwd),
            "env": dict(extra_env or {}),
        })
        self.processes[run_id] = proc
        return proc

    def stop(self, run_id):
        self.stopped.append(run_id)
        keys = [k for k in self.processes if k == run_id or k.startswith(f"{run_id}:")]
        for k in keys:
            self.processes.pop(k).terminate()
        return bool(keys)

    def free_port(self, port, log_cb=None):
        self.freed.append(port)
        return []

    async def check_health(self, port, timeout_seconds=5.0, run_id=None):
        self.health_checks.append((port, timeout_seconds, run_id))
        if isinstance(self.healthy, dict):
            return bool(self.healthy.get(port, False))
        return bool(self.healthy)

    def discover_listening_ports(self, run_id):
        return list(self.discovered_ports)

    def inspect_port(self, port):
        return {"port": port, "in_use": port in self.busy_ports}

    def track_containers(self, run_id, names):
        pass


@pytest.fixture
def isolated_routes(monkeypatch):
    """TestClient icin tum routes yan etkilerini izole eder."""
    runs: dict = {}
    runner = _FakeRunner()
    env_calls = {"create_venv": [], "install": [], "stop": []}
    meta_records: list[dict] = []

    monkeypatch.setattr(routes, "active_runs", runs)
    monkeypatch.setattr(routes, "ws_connections", {})
    monkeypatch.setattr(routes, "pending_community", set())
    monkeypatch.setattr(routes, "process_runner", runner)

    monkeypatch.setattr(routes.env_manager, "create_venv",
                        lambda p, log=None, run_id=None: env_calls["create_venv"].append(Path(p)))
    monkeypatch.setattr(routes.env_manager, "install_dependencies",
                        lambda p, cmd, log=None, run_id=None: env_calls["install"].append((Path(p), cmd)) or True)
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda log=None: True)
    monkeypatch.setattr(routes.env_manager, "stop",
                        lambda run_id: env_calls["stop"].append(run_id) or False)

    monkeypatch.setattr(routes.ProjectMetaManager, "find_cached_recipe", lambda *a, **k: None)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result",
                        lambda repo_dir, status, recipe=None, repo_url=None:
                        meta_records.append({"dir": Path(repo_dir), "status": status, "recipe": recipe}))

    monkeypatch.setattr(routes.detector, "scan_ai_requirements", lambda repo_dir: {})
    monkeypatch.setattr(routes.sidecars, "infra_services", lambda d: [])
    monkeypatch.setattr(node_pm, "native_node_major", lambda: None)
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda repo_dir: None))

    def forbidden(*a, **k):
        raise AssertionError(f"Gercek surec/tarayici cagrisi yasak: {a!r}")

    monkeypatch.setattr(routes.subprocess, "Popen", forbidden)
    monkeypatch.setattr(routes.webbrowser, "open", forbidden)
    monkeypatch.setattr(process_runner_module, "subprocess",
                        SimpleNamespace(Popen=forbidden, run=forbidden, PIPE=-1, STDOUT=-2, DEVNULL=-3))

    events: dict[str, threading.Event] = {}
    orig_pipeline = routes._pipeline_with_report

    async def wrapped_pipeline(run_id, request):
        ev = events.setdefault(run_id, threading.Event())
        try:
            await orig_pipeline(run_id, request)
        finally:
            ev.set()

    monkeypatch.setattr(routes, "_pipeline_with_report", wrapped_pipeline)

    def wait_pipeline(run_id: str):
        ev = events.setdefault(run_id, threading.Event())
        assert ev.wait(5.0), f"pipeline {run_id} 5s icinde bitmedi"

    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client,
            runs=runs,
            runner=runner,
            env_calls=env_calls,
            meta_records=meta_records,
            wait_pipeline=wait_pipeline,
        )


# ---------------------------------------------------------------- 1. _sync_env_vars_to_files

@pytest.mark.parametrize("tpl_name", [".env.example", ".env.sample"])
def test_sync_env_provisions_from_template_even_without_user_env(tmp_path, tpl_name):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / tpl_name).write_text("# sablon\nPORT=8000\n", encoding="utf-8")
    logs: list[str] = []

    cleaned = routes._sync_env_vars_to_files([repo], {}, log_cb=logs.append, repo_root=repo)

    assert cleaned == {}
    env_file = repo / ".env"
    assert env_file.exists()
    assert env_file.read_text(encoding="utf-8") == "# sablon\nPORT=8000\n"
    assert any(tpl_name in line for line in logs)


def test_sync_env_updates_existing_preserves_comments_and_appends_new(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env").write_text(
        "# DB ayari\n"
        "OTHER_KEY=keep_me\n"
        "API_KEY=old_value\n"
        "\n"
        "# son yorum\n",
        encoding="utf-8",
    )

    cleaned = routes._sync_env_vars_to_files(
        [repo],
        {"API_KEY": "new_value", "NEW_TOKEN": "tok123"},
        repo_root=repo,
    )

    assert cleaned == {"API_KEY": "new_value", "NEW_TOKEN": "tok123"}
    lines = (repo / ".env").read_text(encoding="utf-8").splitlines()
    assert lines == [
        "# DB ayari",
        "OTHER_KEY=keep_me",
        "API_KEY=new_value",
        "",
        "# son yorum",
        "NEW_TOKEN=tok123",
    ]


def test_sync_env_skips_empty_and_none_values(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env").write_text("EXISTING=1\n", encoding="utf-8")

    cleaned = routes._sync_env_vars_to_files(
        [repo],
        {"EMPTY": "", "SPACES": "   ", "NONE_VAL": None, "  ": "ignored", "VALID": " ok "},
        repo_root=repo,
    )

    assert cleaned == {"VALID": "ok"}
    content = (repo / ".env").read_text(encoding="utf-8")
    assert "EXISTING=1" in content
    assert "VALID=ok" in content
    assert "EMPTY=" not in content
    assert "SPACES=" not in content
    assert "NONE_VAL=" not in content


def test_sync_env_deduplicates_identical_dirs(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env.example").write_text("A=1\n", encoding="utf-8")
    logs: list[str] = []

    routes._sync_env_vars_to_files([repo, repo, repo], {"B": "2"}, log_cb=logs.append, repo_root=repo)

    provision_logs = [line for line in logs if "[ENV] Provisioned" in line]
    assert len(provision_logs) == 1
    assert (repo / ".env").read_text(encoding="utf-8").splitlines() == ["A=1", "B=2"]


def test_sync_env_refuses_dir_outside_repo_root(tmp_path):
    repo = tmp_path / "repo"
    outside = tmp_path / "outside"
    repo.mkdir()
    outside.mkdir()
    logs: list[str] = []

    routes._sync_env_vars_to_files([outside], {"SECRET": "val"}, log_cb=logs.append, repo_root=repo)

    assert not (outside / ".env").exists()
    assert any("[ERROR]" in line and ".env yazılmadı" in line for line in logs)


# ---------------------------------------------------------------- 2. _prepare_python_cmd_and_env

def test_prepare_python_cmd_resolves_venv_priority(monkeypatch, tmp_path):
    target_dir = tmp_path / "repo"
    svc_dir = target_dir / "backend"
    svc_dir.mkdir(parents=True)
    svc_py = svc_dir / ".venv" / "python.exe"
    target_py = target_dir / ".venv" / "python.exe"
    svc_py.parent.mkdir(parents=True)
    target_py.parent.mkdir(parents=True)

    monkeypatch.setattr(
        routes.env_manager,
        "get_python_bin",
        lambda d: svc_py if Path(d) == svc_dir else target_py,
    )

    # 1) Ne svc ne target venv var -> sys.executable
    cmd, _ = routes._prepare_python_cmd_and_env("python app.py", svc_dir, target_dir, None, {})
    assert cmd == [sys.executable, "app.py"]

    # 2) target venv var, svc venv yok -> target_py
    target_py.write_text("", encoding="utf-8")
    cmd, _ = routes._prepare_python_cmd_and_env("python app.py", svc_dir, target_dir, None, {})
    assert cmd == [str(target_py), "app.py"]

    # 3) svc venv var -> svc_py one gecer
    svc_py.write_text("", encoding="utf-8")
    cmd, _ = routes._prepare_python_cmd_and_env("python app.py", svc_dir, target_dir, None, {})
    assert cmd == [str(svc_py), "app.py"]


def test_prepare_python_cmd_wraps_runners_and_injects_flask_app(monkeypatch, tmp_path):
    monkeypatch.setattr(routes.env_manager, "get_python_bin", lambda d: tmp_path / "missing_py")

    cmd_uv, _ = routes._prepare_python_cmd_and_env(
        "uvicorn main:app --port 8000", tmp_path, tmp_path, None, {}
    )
    assert cmd_uv == [sys.executable, "-m", "uvicorn", "main:app", "--port", "8000"]

    cmd_flask, _ = routes._prepare_python_cmd_and_env(
        "flask run --port 5000", tmp_path, tmp_path, "src/app.py", {}
    )
    assert cmd_flask == [sys.executable, "-m", "flask", "--app", "src/app.py", "run", "--port", "5000"]

    # --app zaten varsa tekrar eklenmez
    cmd_flask_explicit, _ = routes._prepare_python_cmd_and_env(
        "flask --app custom.py run", tmp_path, tmp_path, "src/app.py", {}
    )
    assert cmd_flask_explicit == [sys.executable, "-m", "flask", "--app", "custom.py", "run"]


def test_prepare_python_cmd_merges_env_and_pythonpath(monkeypatch, tmp_path):
    target_dir = tmp_path / "repo"
    svc_dir = target_dir / "api"
    svc_dir.mkdir(parents=True)
    monkeypatch.setattr(routes.env_manager, "get_python_bin", lambda d: tmp_path / "missing_py")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "shared_lib"))

    injected = {"API_KEY": "secret1"}
    _, env = routes._prepare_python_cmd_and_env("node index.js", svc_dir, target_dir, None, injected)

    assert env["API_KEY"] == "secret1"
    # injected dict'i mutasyona ugramaz
    assert "PYTHONPATH" not in injected
    py_parts = env["PYTHONPATH"].split(os.pathsep)
    assert py_parts == [
        str(target_dir.resolve()),
        str(svc_dir.resolve()),
        str(tmp_path / "shared_lib"),
    ]


def _setup_venv_py(monkeypatch, venv_dir: Path) -> Path:
    venv_py = venv_dir / ".venv" / "python.exe"
    venv_py.parent.mkdir(parents=True, exist_ok=True)
    venv_py.write_text("", encoding="utf-8")
    monkeypatch.setattr(routes.env_manager, "get_python_bin", lambda _d: venv_py)
    return venv_py


def test_prepare_python_cmd_python3_uses_venv(monkeypatch, tmp_path):
    venv_py = _setup_venv_py(monkeypatch, tmp_path)
    cmd, _ = routes._prepare_python_cmd_and_env("python3 app.py", tmp_path, tmp_path, None, {})
    assert cmd == [str(venv_py), "app.py"]


def test_prepare_python_cmd_python3_module_uvicorn_uses_venv(monkeypatch, tmp_path):
    venv_py = _setup_venv_py(monkeypatch, tmp_path)
    cmd, _ = routes._prepare_python_cmd_and_env(
        "python3 -m uvicorn main:app --port 8000", tmp_path, tmp_path, None, {}
    )
    assert cmd == [str(venv_py), "-m", "uvicorn", "main:app", "--port", "8000"]


def test_prepare_python_cmd_py_launcher_uses_venv(monkeypatch, tmp_path):
    venv_py = _setup_venv_py(monkeypatch, tmp_path)
    cmd, _ = routes._prepare_python_cmd_and_env(
        "py manage.py runserver 0.0.0.0:8000", tmp_path, tmp_path, None, {}
    )
    assert cmd == [str(venv_py), "manage.py", "runserver", "0.0.0.0:8000"]


def test_prepare_python_cmd_case_insensitive_python_uses_venv(monkeypatch, tmp_path):
    venv_py = _setup_venv_py(monkeypatch, tmp_path)
    cmd, _ = routes._prepare_python_cmd_and_env("PYTHON app.py", tmp_path, tmp_path, None, {})
    assert cmd == [str(venv_py), "app.py"]


def test_prepare_python_cmd_case_insensitive_flask_injects_app_and_venv(monkeypatch, tmp_path):
    venv_py = _setup_venv_py(monkeypatch, tmp_path)
    cmd, _ = routes._prepare_python_cmd_and_env(
        "Flask run --port 5000", tmp_path, tmp_path, "src/app.py", {}
    )
    assert cmd == [str(venv_py), "-m", "flask", "--app", "src/app.py", "run", "--port", "5000"]


def test_prepare_python_cmd_python3_falls_back_to_target_venv(monkeypatch, tmp_path):
    target_dir = tmp_path / "repo"
    svc_dir = target_dir / "backend"
    svc_dir.mkdir(parents=True)
    svc_py = svc_dir / ".venv" / "python.exe"
    target_py = target_dir / ".venv" / "python.exe"
    target_py.parent.mkdir(parents=True)
    target_py.write_text("", encoding="utf-8")

    monkeypatch.setattr(
        routes.env_manager,
        "get_python_bin",
        lambda d: svc_py if Path(d) == svc_dir else target_py,
    )

    cmd, _ = routes._prepare_python_cmd_and_env("python3 app.py", svc_dir, target_dir, None, {})
    assert cmd == [str(target_py), "app.py"]


def test_prepare_python_cmd_leaves_non_python_commands_unchanged(monkeypatch, tmp_path):
    _setup_venv_py(monkeypatch, tmp_path)
    cmd_node, _ = routes._prepare_python_cmd_and_env("node server.js", tmp_path, tmp_path, None, {})
    cmd_go, _ = routes._prepare_python_cmd_and_env("go run .", tmp_path, tmp_path, None, {})
    assert cmd_node == ["node", "server.js"]
    assert cmd_go == ["go", "run", "."]


def test_prepare_python_cmd_pythonpath_includes_target_and_svc_preserving_injected_env(monkeypatch, tmp_path):
    target_dir = tmp_path / "repo"
    svc_dir = target_dir / "service"
    svc_dir.mkdir(parents=True)
    _setup_venv_py(monkeypatch, svc_dir)
    monkeypatch.delenv("PYTHONPATH", raising=False)

    injected = {"PORT": "8000", "APP_ENV": "test"}
    cmd, env = routes._prepare_python_cmd_and_env("python3 app.py", svc_dir, target_dir, None, injected)

    assert cmd[1:] == ["app.py"]
    assert env["PORT"] == "8000"
    assert env["APP_ENV"] == "test"
    py_parts = env["PYTHONPATH"].split(os.pathsep)
    assert py_parts[:2] == [str(target_dir.resolve()), str(svc_dir.resolve())]


# ---------------------------------------------------------------- 3. _prepare_dotnet_cmd_and_env (pipeline uzerinden)

def test_prepare_dotnet_cmd_and_env_single_service_sets_flags_and_env(isolated_routes, monkeypatch, tmp_path):
    repo = tmp_path / "dotnet_app"
    repo.mkdir()
    (repo / "App.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk.Web"></Project>', encoding="utf-8")

    monkeypatch.setattr(
        routes.detector,
        "analyze",
        lambda path, port=8000: StackInfo(
            framework="dotnet",
            is_standard=True,
            install_command="dotnet build",
            run_command="dotnet run --project App.csproj",
            has_dockerfile=False,
            services=[],
        ),
    )

    res = isolated_routes.client.post("/api/run", json={"local_path": str(repo), "port": 5100})
    assert res.status_code == 200
    isolated_routes.wait_pipeline(res.json()["run_id"])

    assert len(isolated_routes.runner.started) == 1
    started = isolated_routes.runner.started[0]
    cmd = started["cmd"]
    assert cmd[:2] == ["dotnet", "run"]
    assert "--no-launch-profile" in cmd
    assert "--no-build" in cmd
    assert "--urls" in cmd and "http://0.0.0.0:5100" in cmd
    assert "--project" in cmd and "App.csproj" in cmd

    env = started["env"]
    assert env["ASPNETCORE_ENVIRONMENT"] == "Development"
    assert env["DOTNET_ROLL_FORWARD"] == "LatestMajor"
    assert env["DOTNET_CLI_TELEMETRY_OPTOUT"] == "1"
    assert env["ASPNETCORE_URLS"] == "http://0.0.0.0:5100"
    assert env["baseUrls__webBase"] == "http://localhost:5100/"
    assert env["baseUrls__apiBase"] == "http://localhost:5100/api/"


def test_prepare_dotnet_cmd_and_env_multi_service_sets_base_urls_and_preserves_explicit_urls(
    isolated_routes, tmp_path
):
    repo = tmp_path / "dotnet_multi"
    (repo / "web").mkdir(parents=True)
    (repo / "api").mkdir(parents=True)

    svcs = [
        {
            "id": "fe", "role": "frontend", "name": "Web", "framework": "dotnet",
            "working_dir": "web", "install_command": "dotnet restore",
            "run_command": "dotnet run --urls=http://0.0.0.0:5201", "port": 5201, "enabled": True,
        },
        {
            "id": "be", "role": "backend", "name": "Api", "framework": "dotnet",
            "working_dir": "api", "install_command": "dotnet build",
            "run_command": "dotnet run --project Api.csproj", "port": 5202, "enabled": True,
        },
    ]

    res = isolated_routes.client.post("/api/run", json={"local_path": str(repo), "port": 5201, "services": svcs})
    assert res.status_code == 200
    isolated_routes.wait_pipeline(res.json()["run_id"])

    assert len(isolated_routes.runner.started) == 2
    fe_started, be_started = isolated_routes.runner.started
    # --urls= zaten varsa tekrar --urls eklenmez; install_command'da build yoksa --no-build eklenmez
    assert fe_started["cmd"].count("--urls=http://0.0.0.0:5201") == 1
    assert "--urls" not in fe_started["cmd"]
    assert "--no-build" not in fe_started["cmd"]
    assert "--no-launch-profile" in fe_started["cmd"]

    assert be_started["env"]["baseUrls__webBase"] == "http://localhost:5201/"
    assert be_started["env"]["baseUrls__apiBase"] == "http://localhost:5202/api/"


def test_prepare_dotnet_cmd_and_env_leaves_non_dotnet_command_untouched(isolated_routes, monkeypatch, tmp_path):
    repo = tmp_path / "node_app"
    repo.mkdir()
    (repo / "package.json").write_text('{"name":"x","scripts":{"start":"node server.js"}}', encoding="utf-8")

    monkeypatch.setattr(
        routes.detector,
        "analyze",
        lambda path, port=8000: StackInfo(
            framework="node", is_standard=True, install_command="npm install", run_command="node server.js",
            has_dockerfile=False, services=[],
        ),
    )

    res = isolated_routes.client.post("/api/run", json={"local_path": str(repo), "port": 3100})
    assert res.status_code == 200
    isolated_routes.wait_pipeline(res.json()["run_id"])

    started = isolated_routes.runner.started[0]
    assert started["cmd"] == ["node", "server.js"]
    assert "ASPNETCORE_URLS" not in started["env"]


# ---------------------------------------------------------------- 4. _health_timeout

@pytest.mark.parametrize("framework, expected", [
    ("node_docker", 900.0),
    ("python_docker", 900.0),
    ("dockerfile", 900.0),
    ("dotnet", 90.0),
    ("rust", 90.0),
    ("java_maven", 90.0),
    ("java_gradle", 90.0),
    ("nextjs", 90.0),
    ("fastapi", 40.0),
    ("flask", 40.0),
    ("node", 40.0),
])
def test_health_timeout_by_framework(framework, expected):
    assert routes._health_timeout(framework) == expected


# ---------------------------------------------------------------- 5. _health_with_port_discovery

@pytest.mark.asyncio
async def test_health_with_port_discovery_initial_port_healthy(monkeypatch):
    runner = _FakeRunner(healthy={8000: True}, discovered_ports=[8080])
    monkeypatch.setattr(routes, "process_runner", runner)
    logs: list[str] = []

    ok, port = await routes._health_with_port_discovery(8000, "run-1", 40.0, logs.append)

    assert (ok, port) == (True, 8000)
    assert runner.health_checks == [(8000, 40.0, "run-1")]
    assert logs == []


@pytest.mark.asyncio
async def test_health_with_port_discovery_discovered_port_healthy(monkeypatch):
    runner = _FakeRunner(healthy={8000: False, 8080: True}, discovered_ports=[8000, 8080])
    monkeypatch.setattr(routes, "process_runner", runner)
    logs: list[str] = []

    ok, port = await routes._health_with_port_discovery(8000, "run-2", 40.0, logs.append)

    assert (ok, port) == (True, 8080)
    assert runner.health_checks == [(8000, 40.0, "run-2"), (8080, 4.0, "run-2")]
    assert any(":8080" in line and "[PORT]" in line for line in logs)


@pytest.mark.asyncio
async def test_health_with_port_discovery_all_unhealthy(monkeypatch):
    runner = _FakeRunner(healthy=False, discovered_ports=[8080, 9090])
    monkeypatch.setattr(routes, "process_runner", runner)
    logs: list[str] = []

    ok, port = await routes._health_with_port_discovery(8000, "run-3", 40.0, logs.append)

    assert (ok, port) == (False, 8000)
    assert [p for p, _, _ in runner.health_checks] == [8000, 8080, 9090]
    assert logs == []


# ---------------------------------------------------------------- 6. _warn_backstage_ports

def test_warn_backstage_ports_logs_only_when_ports_busy(monkeypatch):
    runner = _FakeRunner(busy_ports={7007})
    monkeypatch.setattr(routes, "process_runner", runner)

    logs_free: list[str] = []
    routes._warn_backstage_ports([3000, 3001], logs_free.append)
    assert logs_free == []

    logs_busy: list[str] = []
    routes._warn_backstage_ports([3000, 7007], logs_busy.append)
    assert len(logs_busy) == 1
    assert "[WARNING] Backstage" in logs_busy[0]
    assert "7007" in logs_busy[0]


# ---------------------------------------------------------------- 7. API uc noktalari

def test_api_health_returns_ok(isolated_routes):
    res = isolated_routes.client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_api_status_unknown_returns_404(isolated_routes):
    res = isolated_routes.client.get("/api/status/yok")
    assert res.status_code == 404
    assert res.json() == {"detail": "Run not found"}


def test_api_stop_marks_stopped_and_calls_env_and_process_stop(isolated_routes, tmp_path):
    repo = tmp_path / "app"
    repo.mkdir()
    run_id = "runstop1"
    isolated_routes.runs[run_id] = {
        "status": StatusEnum.RUNNING,
        "target_dir": repo,
        "logs": [],
        "port": 8000,
    }
    isolated_routes.runner.processes[run_id] = _FakeProc(["python", "app.py"], repo)

    res = isolated_routes.client.post(f"/api/stop/{run_id}")
    assert res.status_code == 200
    assert res.json() == {"stopped": True}
    assert isolated_routes.runs[run_id]["status"] == StatusEnum.STOPPED
    assert isolated_routes.env_calls["stop"] == [run_id]
    assert isolated_routes.runner.stopped == [run_id]
    assert isolated_routes.meta_records == [{"dir": repo, "status": "STOPPED", "recipe": None}]


def test_api_open_browser_get_rejects_file_etc_passwd(isolated_routes):
    res = isolated_routes.client.get("/api/open-browser", params={"url": "file:///etc/passwd"})
    assert res.status_code == 400
    assert "Geçersiz" in res.json()["detail"]
