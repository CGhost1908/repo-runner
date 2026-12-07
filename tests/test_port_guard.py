"""Fix #44 (guvenlik G1): port_guard + free_port. Yalniz sahteler; gercek surec oldurme ya da ag yok."""
import subprocess
import sys
import types

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.services import port_guard
from backend.services import process_runner as pr_module
from backend.services.process_runner import ProcessRunner

FAKE_PID, FAKE_PPID = 43476, 43000


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ("REPO_RUNNER_PORT", "REPO_RUNNER_PROTECTED_PORTS", "REPO_RUNNER_PARENT_PID",
              "REPO_RUNNER_DEFAULT_FRONTEND_PORT", "REPO_RUNNER_DEFAULT_BACKEND_PORT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(port_guard.os, "getpid", lambda: FAKE_PID)
    monkeypatch.setattr(port_guard.os, "getppid", lambda: FAKE_PPID, raising=False)
    monkeypatch.setitem(sys.modules, "psutil", None)  # varsayilan: psutil yok -> yalniz ust surec


@pytest.fixture
def fake_kill(monkeypatch):
    calls: list[list[str]] = []

    def fake_run(cmd, *a, **k):
        calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(pr_module.subprocess, "run", fake_run)
    monkeypatch.setattr(pr_module.os, "name", "nt")
    table: dict[int, list[dict]] = {}
    monkeypatch.setattr(ProcessRunner, "_scan_all_tcp_listeners", lambda self: table)
    return calls, table


def _listener(pid, port):
    return {"pid": pid, "process_name": "app.exe", "address": f"0.0.0.0:{port}"}


def _killed(calls):
    return [int(c[-1]) for c in calls if c and c[0] == "taskkill"]


@pytest.mark.parametrize("port", [80, 445, 135, 0, 1023])
def test_system_ports_refused(port):
    ok, reason = port_guard.is_freeable_port(port)
    assert not ok and "sistem" in reason
    assert not port_guard.is_port_in_range(port)


def test_port_above_range_refused():
    ok, reason = port_guard.is_freeable_port(70000)
    assert not ok and reason


@pytest.mark.parametrize("port", [7000, 7001, 7097, 7098, 7099])
def test_runner_ports_refused(port):
    ok, reason = port_guard.is_freeable_port(port)
    assert not ok and "korunuyor" in reason


def test_env_protected_ports_refused_and_invalid_ignored(monkeypatch):
    monkeypatch.setenv("REPO_RUNNER_PROTECTED_PORTS", "9123, abc,,99999,-5, 9124")
    ports = port_guard.protected_ports()
    assert {9123, 9124} <= ports
    assert 99999 not in ports and -5 not in ports
    assert not port_guard.is_freeable_port(9123)[0]


def test_server_port_from_env_refused(monkeypatch):
    monkeypatch.setenv("REPO_RUNNER_PORT", "7555")
    assert not port_guard.is_freeable_port(7555)[0]
    monkeypatch.setenv("REPO_RUNNER_PORT", "not-a-port")
    assert port_guard.is_freeable_port(7555)[0]


def test_dev_port_8080_allowed():
    assert port_guard.is_freeable_port(8080) == (True, "")


def test_protected_pids_without_psutil():
    pids = port_guard.protected_pids()
    assert {FAKE_PID, FAKE_PPID, 0, 4} <= pids
    assert port_guard.is_protected_pid(FAKE_PPID)
    assert port_guard.is_protected_pid(3)
    assert not port_guard.is_protected_pid(51000)


def test_parent_chain_via_fake_psutil(monkeypatch):
    class FakeProc:
        def __init__(self, pid):
            self.pid = pid

        def parent(self):
            return FakeProc(self.pid - 1) if self.pid > FAKE_PPID - 10 else None

    monkeypatch.setitem(sys.modules, "psutil", types.SimpleNamespace(Process=FakeProc))
    pids = port_guard.protected_pids()
    assert {FAKE_PPID - i for i in range(0, 6)} <= pids  # ust surec + 5 seviye
    assert FAKE_PPID - 6 not in pids


def test_free_port_skips_parent_and_kills_without_tree(fake_kill):
    calls, table = fake_kill
    table[8080] = [_listener(FAKE_PPID, 8080), _listener(4, 8080), _listener(51000, 8080)]
    assert ProcessRunner().free_port(8080) == [51000]
    assert _killed(calls) == [51000]
    taskkills = [c for c in calls if c[0] == "taskkill"]
    assert taskkills == [["taskkill", "/F", "/PID", "51000"]]
    assert all("/T" not in c for c in taskkills)


def test_free_port_refused_port_never_kills(fake_kill, monkeypatch):
    calls, table = fake_kill
    monkeypatch.setenv("REPO_RUNNER_PROTECTED_PORTS", "8500")
    table[8500] = [_listener(51000, 8500)]
    logs = []
    assert ProcessRunner().free_port(8500, logs.append) == []
    assert calls == [] and logs and "korunuyor" in logs[0]


def test_api_status_codes_and_success_shape(fake_kill):
    calls, table = fake_kill
    table[8080] = [_listener(51000, 8080)]
    with TestClient(app) as c:
        r80 = c.post("/api/ports/free/80")
        r7000 = c.post("/api/ports/free/7000")
        ok = c.post("/api/ports/free/8080")
    assert r80.status_code == 400 and "sistem" in r80.json()["detail"]
    assert r7000.status_code == 400 and "korunuyor" in r7000.json()["detail"]
    assert ok.status_code == 200
    assert ok.json() == {"status": "freed", "port": 8080, "killed_pids": [51000]}
