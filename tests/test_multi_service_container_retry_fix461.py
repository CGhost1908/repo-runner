"""Fix #461: cok servisli kosuda Windows'a ozgu hatayla dusen TEK servis konteynerde bir kez denenir, otekiler durmaz.

Kanit: steponeerror__ip-radar__c6fcbf4.log -> `[BACKEND :8308] ModuleNotFoundError: No module named 'fcntl'`, on yuz canli.
Surec/Docker/ag yok.
"""
import asyncio
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest, ServiceConfig, StatusEnum
from backend.services import windows_container as wc
from backend.services.process_runner import ProcessRunner

FCNTL = ['  File "C:\\ws\\ip-radar\\backend\\ipdb\\_ops_store.py", line 46, in <module>', "    import fcntl",
         "ModuleNotFoundError: No module named 'fcntl'"]


class Runner:
    """Yerel arka uc `crash` satirlariyla cikar; docker komutu ve on yuz saglikli kalir."""

    def __init__(self, crash, docker_ok=True):
        self.crash, self.docker_ok, self.live, self.started, self.stopped = crash, docker_ok, {}, [], []

    def start(self, key, cmd, cwd, log_cb=None, extra_env=None):
        if key in self.live:                       # gercek start() ayni anahtari durdurur -> cocuklari da
            self.stop(key)
        ok = self.docker_ok if cmd[0] == "docker" else "uvicorn" not in cmd
        for ln in [] if ok else self.crash:
            log_cb(ln)
        self.started.append((key, list(cmd)))
        self.live[key] = ok
        return SimpleNamespace(poll=lambda: None if ok else 1, returncode=None if ok else 1)

    def stop(self, key, children=True):
        gone = [k for k in self.live if k == key or (children and k.startswith(key + ":"))]
        for k in gone:
            self.live.pop(k)
        self.stopped += gone
        return bool(gone)

    def free_port(self, port, log=None):
        return []

    def discover_listening_ports(self, key):
        return []

    async def check_health(self, port, timeout_seconds=5.0, run_id=None):
        return self.live.get(run_id, False)


def _run(tmp_path, monkeypatch, runner, install_fail=(), windows=True):
    (tmp_path / "backend").mkdir()
    (tmp_path / "frontend").mkdir()
    monkeypatch.setattr(wc, "_is_windows", lambda: windows)
    monkeypatch.setattr(wc.shutil, "which", lambda n: "docker")
    monkeypatch.setattr(routes, "process_runner", runner)
    monkeypatch.setattr(routes.repo_manager, "prepare_repo", lambda req, rid: tmp_path)
    monkeypatch.setattr(routes.detector, "analyze", lambda d, port=0: SimpleNamespace(
        framework="fastapi", is_standard=True, ai_requirements=None, install_command=None, run_command=None,
        entrypoint=None, services=[], detected_files=[]))
    monkeypatch.setattr(routes.sidecars, "infra_services", lambda d: [])

    def install(d, cmd, log=None, rid=None):
        for ln in install_fail:
            log(ln)
        return not (install_fail and cmd.startswith("pip"))

    monkeypatch.setattr(routes.env_manager, "create_venv", lambda *a, **k: None)
    monkeypatch.setattr(routes.env_manager, "install_dependencies", install)
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda *a: True)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", lambda **k: None)
    svcs = [ServiceConfig(id="backend", role="backend", name="API", framework="fastapi", working_dir="backend",
                          install_command="pip install -r requirements.txt",
                          run_command="uvicorn main:app --host 0.0.0.0 --port 8308", port=8308),
            ServiceConfig(id="frontend", role="frontend", name="Web", framework="vite", working_dir="frontend",
                          install_command="npm install", run_command="npm run dev", port=5173)]
    runs = {"r": {"status": StatusEnum.CLONING, "logs": []}}
    monkeypatch.setattr(routes, "active_runs", runs)
    monkeypatch.setattr(routes, "broadcast_log", lambda rid, m: runs[rid]["logs"].append(m))
    asyncio.run(routes._execute_pipeline("r", RunRequest(services=svcs, port=8308)))
    return runs["r"]


def test_only_the_failed_backend_moves_to_a_container(tmp_path, monkeypatch):
    runner = Runner(FCNTL)
    run = _run(tmp_path, monkeypatch, runner)
    assert [k for k, _ in runner.started] == ["r", "r:frontend", "r"]
    assert runner.started[2][1][0] == "docker" and runner.stopped == ["r"]     # on yuz hic durmadi
    assert run["is_healthy"] is True and run["status"] == StatusEnum.RUNNING
    assert run[wc.SERVICE_RETRY_KEY] == {"backend": "posix_module"}
    assert run["services"][0]["framework"] == "fastapi_docker" and run["services"][1]["run_command"] == "npm run dev"


def test_one_retry_only_and_failure_stays_a_failure(tmp_path, monkeypatch):
    runner = Runner(FCNTL, docker_ok=False)
    run = _run(tmp_path, monkeypatch, runner)
    assert len(runner.started) == 3 and run["is_healthy"] is False and run["status"] == StatusEnum.FAILED


@pytest.mark.parametrize("crash,windows", [(["ValueError: boom"], True), (FCNTL, False)])
def test_no_signature_or_not_windows_behaves_as_before(tmp_path, monkeypatch, crash, windows):
    runner = Runner(crash)
    run = _run(tmp_path, monkeypatch, runner, windows=windows)
    assert len(runner.started) == 2 and runner.stopped == [] and run["status"] == StatusEnum.FAILED


def test_install_failure_moves_only_that_service(tmp_path, monkeypatch):
    fail = ['    subprocess.check_call(["npm", "ci"])', "FileNotFoundError: [WinError 2] The system cannot find the file"]
    runner = Runner(FCNTL)
    run = _run(tmp_path, monkeypatch, runner, install_fail=fail)
    assert [(k, c[0]) for k, c in runner.started] == [("r", "docker"), ("r:frontend", "npm")]
    assert run["is_healthy"] is True and runner.stopped == []


def test_real_stop_without_children_keeps_other_services(monkeypatch):
    pr = ProcessRunner()
    killed = []
    monkeypatch.setattr("backend.services.process_runner.subprocess.run", lambda a, **k: killed.append(a))
    pr._processes = {"r": SimpleNamespace(pid=1, terminate=lambda: None, wait=lambda timeout: None),
                     "r:frontend": SimpleNamespace(pid=2)}
    pr._containers = {"r:frontend": ["c2"]}
    assert pr.stop("r", False) is True
    assert list(pr._processes) == ["r:frontend"] and pr._containers == {"r:frontend": ["c2"]}


@pytest.mark.parametrize("children,swept", [(False, 0), (True, 2)])
def test_orphan_sweep_spares_services_that_keep_running(monkeypatch, tmp_path, children, swept):
    """steponeerror/ip-radar (d93fd1b): arka uc konteynere gecerken #139 temizligi repo klasorundeki on yuzu de kapatti."""
    from types import SimpleNamespace
    from backend.services import orphan_sweep, process_runner as pr
    calls, runner = [], pr.ProcessRunner()
    monkeypatch.setattr(orphan_sweep, "sweep", lambda *a: calls.append(a))
    monkeypatch.setattr(pr.subprocess, "run", lambda *a, **k: None)
    for key in ("r", "r:frontend"):
        runner._processes[key] = SimpleNamespace(pid=0, terminate=lambda: None, wait=lambda timeout: None, kill=lambda: None)
        runner._started[key] = (tmp_path, 1.0)
    runner.stop("r", children=children)
    assert len(calls) == swept and ("r:frontend" in runner._processes) is (not children)
