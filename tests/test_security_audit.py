"""Komut calistirma guvenlik denetimi, adim 1 (2026-12-07).

Her yuksek/orta risk icin strict xfail bir yeniden uretim testi; zaten korunan noktalar icin normal test.
Hicbir gercek surec calismaz ya da oldurulmez: subprocess.run/Popen, os.getpid/getppid ve
ProcessRunner._scan_all_tcp_listeners sahtelenir. Ayrintilar: docs/repo-trials/2026-12-07.md,
"Guvenlik denetimi (komut calistirma)".
"""
import base64
import json
import os
import subprocess

import pytest
from fastapi.testclient import TestClient

from backend.api import routes
from backend.main import app
from backend.services import contribution as contrib
from backend.services import node_pm
from backend.services import process_runner as pr_module
from backend.services.process_runner import ProcessRunner

EVIL_ORIGIN = "https://evil.example"
CMD_METACHARS = set('&|<>^%"')


# ---------------------------------------------------------------- sahteler

class KillRecorder:
    """process_runner modulunun subprocess.run'i yerine: taskkill cagrilarini kaydeder, hicbir sey calistirmaz."""

    def __init__(self):
        self.calls: list[list[str]] = []

    def __call__(self, cmd, *args, **kwargs):
        self.calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    @property
    def killed(self) -> list[int]:
        return [int(c[-1]) for c in self.calls if c and c[0] == "taskkill"]


def _listener(pid, port, name="app.exe"):
    return {"pid": pid, "process_name": name, "address": f"0.0.0.0:{port}"}


@pytest.fixture
def fake_kill(monkeypatch):
    """Windows yolunu zorlar, netstat yerine sabit dinleyici tablosu verir, taskkill'i kaydeder."""
    rec = KillRecorder()
    monkeypatch.setattr(pr_module.subprocess, "run", rec)
    monkeypatch.setattr(pr_module.os, "name", "nt")
    monkeypatch.setattr(pr_module.os, "getpid", lambda: 43476)
    monkeypatch.setattr(pr_module.os, "getppid", lambda: 43000, raising=False)
    table: dict[int, list[dict]] = {}
    monkeypatch.setattr(ProcessRunner, "_scan_all_tcp_listeners", lambda self: table)
    return rec, table


@pytest.fixture
def client(fake_kill):
    with TestClient(app) as c:
        yield c


class FakePopen:
    instances: list["FakePopen"] = []

    def __init__(self, args, **kwargs):
        self.args, self.kwargs = list(args), kwargs
        self.pid, self.stdout, self.returncode = 50001, None, None
        FakePopen.instances.append(self)

    def poll(self):
        return self.returncode


# ---------------------------------------------------------------- korunan noktalar (gecmeli)

@pytest.mark.parametrize("port", [7000, 7001])
def test_free_port_refuses_protected_ui_and_api_ports(fake_kill, client, port):
    rec, table = fake_kill
    table[port] = [_listener(12345, port)]
    assert ProcessRunner().free_port(port) == []
    assert client.post(f"/api/ports/free/{port}").status_code == 400
    assert rec.killed == []


def test_free_port_never_kills_own_pid(fake_kill):
    rec, table = fake_kill
    table[8123] = [_listener(43476, 8123, "python.exe"), _listener(51000, 8123, "node.exe")]
    assert ProcessRunner().free_port(8123) == [51000]
    assert rec.killed == [51000]


def test_process_runner_start_uses_argv_list_without_shell(monkeypatch, tmp_path):
    FakePopen.instances.clear()
    monkeypatch.setattr(pr_module.subprocess, "Popen", FakePopen)
    ProcessRunner().start("sec1", ["python", "app.py", "a&b"], tmp_path)
    (p,) = FakePopen.instances
    assert isinstance(p.args, list) and p.args[-1] == "a&b"
    assert not p.kwargs.get("shell")


def test_git_calls_use_argv_and_no_shell():
    seen = []

    def runner(cmd, **kw):
        seen.append((cmd, kw))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    contrib._git(["commit", "-m", 'x"; rm -rf / & calc'], "repo", runner)
    cmd, kw = seen[0]
    assert cmd == ["git", "commit", "-m", 'x"; rm -rf / & calc']
    assert kw["shell"] is False


def test_push_token_never_in_argv_and_masked_in_errors():
    token = "ghp_AUDITSECRET42"
    b64 = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    seen = []

    def failing_runner(cmd, **kw):
        seen.append((cmd, kw))
        return subprocess.CompletedProcess(cmd, 128, stdout="", stderr=f"fatal: auth {token} {b64}")

    with pytest.raises(contrib.ContributionError) as exc:
        contrib.push_branch("repo", "issue-1-x", token=token, runner=failing_runner)
    cmd, kw = seen[0]
    assert all(token not in a and b64 not in a for a in cmd)
    assert not any(a.startswith("https://") and "@" in a for a in cmd)
    assert kw["env"]["GIT_CONFIG_VALUE_0"] == f"AUTHORIZATION: basic {b64}"
    assert token not in str(exc.value) and b64 not in str(exc.value)


def test_open_browser_rejects_non_local_before_any_opener(monkeypatch):
    called = []
    monkeypatch.setattr(routes.os, "startfile", lambda *a: called.append(a), raising=False)
    monkeypatch.setattr(routes.webbrowser, "open", lambda *a, **k: called.append(a))
    monkeypatch.setattr(routes.subprocess, "Popen", lambda *a, **k: called.append(a))
    with TestClient(app) as c:
        res = c.post("/api/open-browser", json={"url": 'file:///C:/Windows/System32/calc.exe'})
    assert res.status_code == 400 and called == []


# ---------------------------------------------------------------- acik riskler (strict xfail)

def _fake_pipeline(monkeypatch):
    started = []

    async def fake_pipeline(run_id, request):
        started.append(request.custom_run_command)

    monkeypatch.setattr(routes, "_pipeline_with_report", fake_pipeline)
    return started


def _drop_new_runs(before):
    for rid in set(routes.active_runs) - before:
        routes.active_runs.pop(rid, None)


@pytest.mark.parametrize("headers", [{}, {"content-type": "text/plain"}])
def test_run_rejects_cors_simple_request_bodies(monkeypatch, headers):
    """Korunuyor (FastAPI 0.162): JSON olmayan Content-Type'li/Content-Type'siz govde ayrisilmaz -> 422.
    Tarayicidaki no-cors capraz-site POST (text/plain ya da tipsiz Blob) bu yuzden komut calistiramaz."""
    started = _fake_pipeline(monkeypatch)
    before = set(routes.active_runs)
    body = json.dumps({"local_path": "C:/x", "custom_run_command": "calc.exe"}).encode()
    with TestClient(app) as c:
        res = c.post("/api/run", content=body, headers={"Origin": EVIL_ORIGIN, **headers})
    _drop_new_runs(before)
    # Fix #45 sonrasi capraz-site Origin once middleware'de 403 alir; govde ayrisimi (422) ikinci savunma.
    assert res.status_code in (403, 422)
    assert started == []


# Fix #45 (G2): Host denetimi -> 403
def test_run_rejects_foreign_host_header(monkeypatch):
    started = _fake_pipeline(monkeypatch)
    before = set(routes.active_runs)
    with TestClient(app, base_url="http://rebind.evil.example:7001") as c:
        res = c.post("/api/run", json={"local_path": "C:/x", "custom_run_command": "calc.exe"})
    _drop_new_runs(before)
    assert res.status_code == 403, res.status_code
    assert started == []


# Fix #45 (G3): Origin denetimi -> 403
def test_free_port_rejects_cross_site_origin(fake_kill, client):
    rec, table = fake_kill
    table[8080] = [_listener(51234, 8080, "node.exe")]
    res = client.post("/api/ports/free/8080", headers={"Origin": EVIL_ORIGIN})
    assert res.status_code == 403
    assert rec.killed == []


# Fix #44 (G1): <1024 reddedilir (400)
@pytest.mark.parametrize("port,pid,name", [(445, 4, "System"), (135, 1100, "svchost.exe")])
def test_free_port_refuses_system_ports(fake_kill, client, port, pid, name):
    rec, table = fake_kill
    table[port] = [_listener(pid, port, name)]
    res = client.post(f"/api/ports/free/{port}")
    assert res.status_code == 400
    assert rec.killed == []


# Fix #44 (G1): 7097-7099 korunan portlarda (400)
@pytest.mark.parametrize("port", [7097, 7098, 7099])
def test_free_port_refuses_runner_trial_ports(fake_kill, client, port):
    rec, table = fake_kill
    table[port] = [_listener(43000, port, "python.exe")]
    assert client.post(f"/api/ports/free/{port}").status_code == 400
    assert rec.killed == []


# Fix #44 (G1): os.getppid() ve ust zincir korunur; taskkill /T yok
def test_free_port_never_kills_parent_process(fake_kill):
    rec, table = fake_kill
    table[8200] = [_listener(43000, 8200, "python.exe")]  # 43000 = sahte os.getppid()
    ProcessRunner().free_port(8200)
    assert 43000 not in rec.killed


# Fix #46 (G4, BatBadBut): .cmd/.bat shim'ine metakarakter giden argv reddedilir, surec baslatilmaz.
def test_node_cmd_shim_does_not_receive_cmd_metacharacters(monkeypatch, tmp_path):
    FakePopen.instances.clear()
    monkeypatch.setattr(pr_module.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(node_pm.os, "name", "nt")
    monkeypatch.setattr(node_pm.shutil, "which", lambda name: "C:/fake/" + name)
    # Depodan/README'den/topluluk tarifinden gelen run_command; routes.py str.split ile argv'ye boler.
    cmd = "npm run dev -- --port 8000&calc.exe".split()
    with pytest.raises(pr_module.UnsafeShimArgsError):
        ProcessRunner().start("sec2", cmd, tmp_path)
    # Hicbir .cmd/.bat Popen'i metakarakterli argumanla olusturulmamali.
    for p in FakePopen.instances:
        if p.args[0].lower().endswith((".cmd", ".bat")):
            assert not any(CMD_METACHARS & set(a) for a in p.args[1:]), p.args
    assert FakePopen.instances == []
