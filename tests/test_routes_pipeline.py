"""routes.py hat uc noktalari: /detect, /run, /status, /stop, /open-browser.

Gercek surec, docker, tarayici, ag ve uyku yok: routes modulunun baktigi her yan etki burada sahtelenir
(patch where used). Arka plan pipeline'i TestClient portal dongusunde kosar; bitisi bir Event ile beklenir.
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
from backend.services import node_pm
from backend.services import process_runner as process_runner_module
from backend.services.env_manager import EnvManager
from backend.services.process_runner import ProcessRunner

PIPELINE_WAIT_S = 5.0


# ---------------------------------------------------------------- sahteler

class FakeProcess:
    """subprocess.Popen yerine: kill/terminate/wait cagrilarini kaydeder."""

    _next_pid = 40000

    def __init__(self, cmd=None, cwd=None):
        FakeProcess._next_pid += 1
        self.pid = FakeProcess._next_pid
        self.returncode = None
        self.cmd, self.cwd = cmd, cwd
        self.calls: list[str] = []

    def poll(self):
        return self.returncode

    def terminate(self):
        self.calls.append("terminate")
        self.returncode = -15

    def kill(self):
        self.calls.append("kill")
        self.returncode = -9

    def wait(self, timeout=None):
        self.calls.append("wait")
        return self.returncode


class FakeClock:
    def __init__(self):
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self):
        return self.now

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class FakeRunner:
    """routes.process_runner yerine: start() komutu ve cwd'yi kaydeder, FakeProcess dondurur."""

    def __init__(self, healthy=True):
        self.healthy = healthy
        self.started: list[dict] = []
        self.processes: dict[str, FakeProcess] = {}
        self.stopped: list[str] = []
        self.freed: list[int] = []
        self.health_checks: list[int] = []

    def start(self, run_id, cmd, cwd, log_cb=None, extra_env=None):
        proc = FakeProcess(list(cmd), Path(cwd))
        self.started.append({"run_id": run_id, "cmd": list(cmd), "cwd": Path(cwd), "env": dict(extra_env or {})})
        self.processes[run_id] = proc
        return proc

    def stop(self, run_id):
        keys = [k for k in self.processes if k == run_id or k.startswith(f"{run_id}:")]
        for k in keys:
            self.processes.pop(k).terminate()
            self.stopped.append(k)
        return bool(keys)

    def free_port(self, port, log_cb=None):
        self.freed.append(port)
        return []

    async def check_health(self, port, timeout_seconds=5.0, run_id=None):
        self.health_checks.append(port)
        return self.healthy

    def discover_listening_ports(self, run_id):
        return []

    def inspect_port(self, port):
        return {"port": port, "in_use": False}

    def track_containers(self, run_id, names):
        pass

    def get_process(self, run_id):
        return self.processes.get(run_id)


# ---------------------------------------------------------------- fixture'lar

@pytest.fixture
def fake_clock(monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(routes, "time", SimpleNamespace(monotonic=clock.monotonic, time=clock.time,
                                                        sleep=clock.sleep))
    return clock


@pytest.fixture
def registry(monkeypatch):
    """Her test temiz kayit defteriyle baslar; monkeypatch eski sozlukleri geri koyar."""
    runs: dict = {}
    monkeypatch.setattr(routes, "active_runs", runs)
    monkeypatch.setattr(routes, "ws_connections", {})
    monkeypatch.setattr(routes, "pending_community", set())
    return runs


@pytest.fixture
def fake_runner(monkeypatch):
    runner = FakeRunner()
    monkeypatch.setattr(routes, "process_runner", runner)
    return runner


@pytest.fixture
def fake_env(monkeypatch):
    calls: dict[str, list] = {"create_venv": [], "install": [], "docker": [], "stop": []}

    def create_venv(path, log=None, run_id=None):
        calls["create_venv"].append(Path(path))

    def install_dependencies(path, cmd, log=None, run_id=None):
        calls["install"].append((Path(path), cmd))
        return True

    def ensure_docker_daemon(log=None):
        calls["docker"].append(True)
        return True

    def stop(key):
        calls["stop"].append(key)
        return False

    for name, fn in (("create_venv", create_venv), ("install_dependencies", install_dependencies),
                     ("ensure_docker_daemon", ensure_docker_daemon), ("stop", stop)):
        monkeypatch.setattr(routes.env_manager, name, fn)
    return calls


@pytest.fixture
def fake_meta(monkeypatch):
    """Kayitli tarif onbellegi ve sonuc yazimi: calisma alani okunmaz, meta dosyasi yazilmaz."""
    recorded: list[dict] = []
    monkeypatch.setattr(routes.ProjectMetaManager, "find_cached_recipe", lambda *a, **k: None)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result",
                        lambda repo_dir, status, recipe=None, repo_url=None:
                        recorded.append({"dir": Path(repo_dir), "status": status, "recipe": recipe}))
    return recorded


@pytest.fixture
def quiet_detector(monkeypatch):
    """Ollama yoklamasi (127.0.0.1:11434 urlopen) ve AI planlayici devre disi."""
    monkeypatch.setattr(routes.detector, "scan_ai_requirements", lambda repo_dir: {})
    planned: list = []

    def plan(*a, **k):
        planned.append(a)
        raise AssertionError("AI planner testte cagrilmamali")

    monkeypatch.setattr(routes.ai_planner, "plan", plan)
    monkeypatch.setattr(routes.sidecars, "infra_services", lambda d: [])
    # detector._apply_node_era bunlari cagri aninda import eder: `node --version` ve `git log` surecleri
    monkeypatch.setattr(node_pm, "native_node_major", lambda: None)
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda repo_dir: None))
    return planned


@pytest.fixture
def no_real_spawn(monkeypatch):
    """Son emniyet: routes ve process_runner modullerinden gercek surec/tarayici acilamaz."""
    def forbidden(*a, **k):
        raise AssertionError(f"gercek surec/tarayici cagrisi: {a!r}")

    monkeypatch.setattr(routes.subprocess, "Popen", forbidden)
    monkeypatch.setattr(routes.webbrowser, "open", forbidden)
    monkeypatch.setattr(process_runner_module, "subprocess",
                        SimpleNamespace(Popen=forbidden, run=forbidden, PIPE=-1, STDOUT=-2, DEVNULL=-3))


@pytest.fixture
def pipeline_done(monkeypatch):
    """_pipeline_with_report bitince Event'i set eder; test en fazla PIPELINE_WAIT_S bekler."""
    events: dict[str, threading.Event] = {}
    original = routes._pipeline_with_report

    async def wrapped(run_id, request):
        ev = events.setdefault(run_id, threading.Event())
        try:
            await original(run_id, request)
        finally:
            ev.set()

    monkeypatch.setattr(routes, "_pipeline_with_report", wrapped)

    def wait(run_id):
        ev = events.setdefault(run_id, threading.Event())
        assert ev.wait(PIPELINE_WAIT_S), f"pipeline {run_id} {PIPELINE_WAIT_S}s icinde bitmedi"

    return wait


@pytest.fixture
def client(registry, fake_runner, fake_env, fake_meta, quiet_detector, no_real_spawn, fake_clock, pipeline_done):
    # Context manager: arka plan gorevleri istekler arasinda ayni portal dongusunde yasar.
    with TestClient(app) as c:
        yield c


def _w(root: Path, rel: str, text: str):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _fastapi_repo(root: Path) -> Path:
    _w(root, "requirements.txt", "fastapi\nuvicorn\n")
    _w(root, "main.py", "from fastapi import FastAPI\napp = FastAPI()\n")
    return root


# ---------------------------------------------------------------- /detect

def test_detect_nonexistent_local_path_is_400(client, tmp_path):
    missing = tmp_path / "rr-no-such-dir-7f3a"
    res = client.post("/api/detect", json={"local_path": str(missing), "port": 8000})
    assert res.status_code == 400
    assert res.json()["detail"] == f"Local path does not exist or is not a directory: {missing}"


def test_detect_without_source_is_400(client):
    res = client.post("/api/detect", json={"port": 8000})
    assert res.status_code == 400
    assert res.json()["detail"] == "Either 'repo_url' or 'local_path' must be provided."


@pytest.mark.parametrize("framework, files", [
    ("library", {"package.json": '{"name": "lib", "main": "lib/index.js", '
                                 '"scripts": {"test": "jest", "prepare": "babel src"}}'}),
    ("cli", {"tool.py": "import argparse\nparser = argparse.ArgumentParser()\nparser.parse_args()\n"}),
    ("gae_platform", {"app.yaml": "runtime: python27\napi_version: 1\nthreadsafe: true\n"}),
])
def test_detect_out_of_scope_repos_have_no_run_command(client, tmp_path, framework, files):
    for rel, text in files.items():
        _w(tmp_path, rel, text)
    res = client.post("/api/detect", json={"local_path": str(tmp_path), "port": 8000})
    assert res.status_code == 200
    data = res.json()
    assert data["framework"] == framework
    assert data["run_command"] is None and data["install_command"] is None
    assert data["services"] == []
    assert data["recipe_source"] == "detector" and data["cached"] is False


# ---------------------------------------------------------------- /run + /status

def test_run_starts_fake_process_with_expected_cmd_and_cwd(client, tmp_path, fake_runner, fake_env,
                                                           fake_meta, pipeline_done, fake_clock):
    repo = _fastapi_repo(tmp_path)
    res = client.post("/api/run", json={"local_path": str(repo), "port": 8765})
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "started" and isinstance(body["run_id"], str) and len(body["run_id"]) == 8
    pipeline_done(body["run_id"])

    assert len(fake_runner.started) == 1
    started = fake_runner.started[0]
    assert started["run_id"] == body["run_id"]
    assert started["cwd"] == repo.resolve()
    # uvicorn -> <python> -m uvicorn main:app ... (venv yok: sys.executable)
    assert started["cmd"][:3] == [sys.executable, "-m", "uvicorn"]
    assert "main:app" in started["cmd"] and "8765" in " ".join(started["cmd"])
    assert str(repo.resolve()) in started["env"]["PYTHONPATH"]

    assert fake_env["install"] == [(repo.resolve(), "pip install -r requirements.txt")]
    assert fake_runner.freed == [8765] and fake_runner.health_checks == [8765]
    assert [r["status"] for r in fake_meta] == ["SUCCESS"]
    assert fake_clock.sleeps == []


def test_status_known_and_unknown_run(client, tmp_path, pipeline_done):
    repo = _fastapi_repo(tmp_path)
    run_id = client.post("/api/run", json={"local_path": str(repo), "port": 8766}).json()["run_id"]
    pipeline_done(run_id)

    res = client.get(f"/api/status/{run_id}")
    assert res.status_code == 200
    data = res.json()
    assert {"status", "logs", "port", "framework", "is_healthy"} <= set(data)
    assert data["status"] == "running" and data["framework"] == "fastapi"
    assert data["is_healthy"] is True and data["port"] == 8766
    assert any("Repository ready" in line for line in data["logs"])

    missing = client.get("/api/status/nope1234")
    assert missing.status_code == 404 and missing.json()["detail"] == "Run not found"


def test_run_out_of_scope_library_is_accepted_then_fails(client, tmp_path, fake_runner, fake_meta,
                                                         pipeline_done, quiet_detector):
    """Mevcut davranis: /run kapsam disi repoyu reddetmez; pipeline 'komut yok' diye FAILED olur."""
    _w(tmp_path, "package.json", '{"name": "lib", "main": "lib/index.js", "scripts": {"test": "jest"}}')
    res = client.post("/api/run", json={"local_path": str(tmp_path), "port": 8767})
    assert res.status_code == 200 and res.json()["status"] == "started"
    run_id = res.json()["run_id"]
    pipeline_done(run_id)

    data = client.get(f"/api/status/{run_id}").json()
    assert data["framework"] == "library" and data["status"] == "failed"
    assert any("No executable launch command found" in line for line in data["logs"])
    assert fake_runner.started == [] and quiet_detector == []
    assert [r["status"] for r in fake_meta] == ["FAILED"]


def test_run_refused_working_dir_skips_service_without_crash(client, tmp_path, fake_runner, fake_env,
                                                             pipeline_done):
    """Fix #55/#56: repo disina cikan working_dir'li servis baslatilmaz; API cokmez, tum calisma hatayla durur
    (Fix #56'dan beri algilayici komutuna dusulmez)."""
    repo = _fastapi_repo(tmp_path / "repo")
    (tmp_path / "outside").mkdir()
    svc = {"id": "evil", "role": "backend", "name": "evil", "framework": "node", "working_dir": "../outside",
           "install_command": "npm ci", "run_command": "npm start", "port": 8770, "enabled": True}
    res = client.post("/api/run", json={"local_path": str(repo), "port": 8770, "services": [svc]})
    assert res.status_code == 200
    run_id = res.json()["run_id"]
    pipeline_done(run_id)

    status = client.get(f"/api/status/{run_id}")
    assert status.status_code == 200
    assert any("Güvenlik: tarif yolu reddedildi (../outside)" in line for line in status.json()["logs"])
    outside = (tmp_path / "outside").resolve()
    assert all(s["cwd"] != outside and "npm" not in s["cmd"] for s in fake_runner.started)
    assert all(p != outside and c != "npm ci" for p, c in fake_env["install"])


# ---------------------------------------------------------------- /stop

def test_stop_terminates_fake_process_and_marks_stopped(client, tmp_path, fake_runner, fake_meta, pipeline_done):
    repo = _fastapi_repo(tmp_path)
    run_id = client.post("/api/run", json={"local_path": str(repo), "port": 8768}).json()["run_id"]
    pipeline_done(run_id)
    proc = fake_runner.processes[run_id]

    res = client.post(f"/api/stop/{run_id}")
    assert res.status_code == 200 and res.json() == {"stopped": True}
    assert proc.calls == ["terminate"] and fake_runner.stopped == [run_id]
    assert client.get(f"/api/status/{run_id}").json()["status"] == "stopped"
    assert fake_meta[-1]["status"] == "STOPPED" and fake_meta[-1]["dir"] == repo.resolve()


def test_stop_unknown_run_is_200_not_stopped(client, fake_runner, fake_env):
    res = client.post("/api/stop/ghost999")
    assert res.status_code == 200 and res.json() == {"stopped": False}
    assert fake_env["stop"] == ["ghost999"] and fake_runner.stopped == []
    assert client.get("/api/status/ghost999").status_code == 404


def test_stop_through_real_process_runner_uses_fake_kill(client, monkeypatch, registry):
    """Gercek ProcessRunner.stop + surec deposu; subprocess.run (taskkill) sahte."""
    runner = ProcessRunner()
    proc = FakeProcess(["python", "x.py"])
    runner._processes["abc12345"] = proc
    runner._processes["abc12345:frontend"] = FakeProcess(["npm", "run", "dev"])
    runs: list = []
    monkeypatch.setattr(process_runner_module, "subprocess",
                        SimpleNamespace(run=lambda cmd, **k: runs.append(cmd), PIPE=-1, STDOUT=-2, DEVNULL=-3))
    monkeypatch.setattr(routes, "process_runner", runner)
    registry["abc12345"] = {"status": "running", "logs": [], "port": 1, "framework": "x", "is_healthy": True}

    assert client.post("/api/stop/abc12345").json() == {"stopped": True}
    assert runner._processes == {}
    assert registry["abc12345"]["status"] == "stopped"
    if os.name == "nt":
        assert ["taskkill", "/F", "/T", "/PID", str(proc.pid)] in runs and len(runs) == 2
    else:
        assert proc.calls[:1] == ["terminate"] and runs == []


# ---------------------------------------------------------------- /open-browser

@pytest.fixture
def fake_browser(monkeypatch, no_real_spawn):
    """os.startfile, webbrowser.open ve shell Popen fallback'i sahte; hangi yolun kullanildigini kaydeder."""
    opened: list[tuple[str, object]] = []

    def startfile(url):
        opened.append(("startfile", url))

    monkeypatch.setattr(routes.os, "startfile", startfile, raising=False)
    monkeypatch.setattr(routes.webbrowser, "open", lambda url: opened.append(("webbrowser", url)) or True)
    monkeypatch.setattr(routes.subprocess, "Popen", lambda cmd, **k: opened.append(("popen", cmd)))
    return opened


def test_open_browser_uses_fake_opener_only(client, fake_browser, monkeypatch):
    res = client.post("/api/open-browser", json={"url": "  http://localhost:8765/  "})
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "url": "http://localhost:8765/", "opened": True}
    assert fake_browser == [("startfile", "http://localhost:8765/")]

    # startfile yoksa (POSIX) webbrowser.open; GET varyanti ayni yolu kullanir
    monkeypatch.delattr(routes.os, "startfile")
    res = client.get("/api/open-browser", params={"url": "http://127.0.0.1:3000"})
    assert res.json()["opened"] is True
    assert fake_browser[-1] == ("webbrowser", "http://127.0.0.1:3000")

    assert client.post("/api/open-browser", json={"url": "   "}).status_code == 400

    # 0.0.0.0 acilirken 127.0.0.1'e cevrilir; yanit sekli degismez
    res = client.post("/api/open-browser", json={"url": "http://0.0.0.0:5173/"})
    assert res.json() == {"status": "ok", "url": "http://0.0.0.0:5173/", "opened": True}
    assert fake_browser[-1] == ("webbrowser", "http://127.0.0.1:5173/")


@pytest.mark.parametrize("url", ["file:///C:/Windows/System32/calc.exe", "javascript:alert(1)",
                                 "https://evil.example.com/"])
def test_open_browser_refuses_non_http_or_non_localhost(client, fake_browser, url):
    """Fix #43: sema/host kontrolu; reddedilen URL hicbir aciciya ulasmaz."""
    res = client.post("/api/open-browser", json={"url": url})
    assert res.status_code == 400
    assert fake_browser == []


def test_open_browser_shell_fallback_is_not_injectable(client, fake_browser, monkeypatch):
    """Fix #43: win32 fallback'i kabuk kullanmaz; URL Popen'a liste argumani olarak gider."""
    monkeypatch.setattr(routes.os, "startfile", lambda url: (_ for _ in ()).throw(OSError("no assoc")),
                        raising=False)
    monkeypatch.setattr(routes.webbrowser, "open", lambda url: False)
    monkeypatch.setattr(routes, "sys", SimpleNamespace(platform="win32", executable=sys.executable))
    # Bosluklu enjeksiyon dogrulamada reddedilir, fallback'e hic ulasmaz
    assert client.post("/api/open-browser", json={"url": 'http://localhost/" & calc & "'}).status_code == 400
    assert fake_browser == []
    # Bosluksuz enjeksiyon dogrulamayi gecse bile kabuga gitmez
    res = client.post("/api/open-browser", json={"url": 'http://localhost/"&calc&"'})
    assert res.status_code == 200
    popen_cmds = [c for kind, c in fake_browser if kind == "popen"]
    assert popen_cmds, "fallback calismadi"
    assert all(isinstance(c, list) and c[-1] == 'http://localhost/"&calc&"' for c in popen_cmds)
