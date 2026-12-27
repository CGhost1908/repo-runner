"""Port bosaltma Docker'in kendisini oldurmez; deneme dongusu ayni sabit portu iki denemeye vermez.

Kapsayici portlarini Windows'ta com.docker.backend.exe dinler. `taskkill` bu surece gidince Docker Desktop kapaniyor,
o anda calisan butun kapsayicilar duruyordu (ApiVault 5173'u isterken temphire.angular, 2026-12-24 10:02).
"""
import subprocess
import threading

import pytest

from backend.services import port_guard
from backend.services import process_runner as pr_module
from backend.services.process_runner import PortBusyError, ProcessRunner
from tools.trials.loop import PortLeases, extra_service_ports

DOCKER_PID = 74552


@pytest.fixture
def docker_port(monkeypatch):
    """5173'u Docker dinliyor; `docker ps` ciktisi teste gore degisir."""
    calls: list[list[str]] = []
    state = {"names": "", "code": 0}

    def fake_run(cmd, *a, **k):
        calls.append(list(cmd))
        is_ps = cmd[:2] == ["docker", "ps"]
        return subprocess.CompletedProcess(cmd, state["code"] if is_ps else 0, state["names"] if is_ps else "", "")

    listener = {"pid": DOCKER_PID, "process_name": "com.docker.backend.exe", "address": "0.0.0.0:5173"}
    monkeypatch.setattr(pr_module.subprocess, "run", fake_run)
    monkeypatch.setattr(pr_module.os, "name", "nt")
    monkeypatch.setattr(ProcessRunner, "_scan_all_tcp_listeners", lambda self: {5173: [listener]})
    return calls, state


def _taskkills(calls):
    return [c for c in calls if c[0] == "taskkill"]


def test_own_stale_container_is_removed_and_docker_survives(docker_port):
    calls, state = docker_port
    state["names"] = "rr_temphireangular_5173\n"
    assert ProcessRunner().free_port(5173) == []
    assert ["docker", "rm", "-f", "-v", "rr_temphireangular_5173"] in calls
    assert _taskkills(calls) == []


def test_foreign_container_is_left_alone_with_clear_error(docker_port):
    calls, state = docker_port
    state["names"] = "my_database\n"
    with pytest.raises(PortBusyError, match="5173.*my_database"):
        ProcessRunner().free_port(5173)
    assert _taskkills(calls) == [] and not [c for c in calls if c[:2] == ["docker", "rm"]]


def test_docker_is_not_killed_when_it_cannot_be_queried(docker_port):
    calls, state = docker_port
    state["code"] = 1
    with pytest.raises(PortBusyError):
        ProcessRunner().free_port(5173)
    assert _taskkills(calls) == []


@pytest.mark.parametrize("name", ["com.docker.backend.exe", "Docker Desktop.exe", "wslrelay.exe"])
def test_docker_processes_recognised(name):
    assert port_guard.is_docker_process(name)


def test_ordinary_process_is_not_docker():
    assert not port_guard.is_docker_process("node.exe") and not port_guard.is_docker_process("")


def test_extra_service_ports_excludes_the_workers_own_port():
    det = {"services": [{"port": 8301}, {"port": 5173}, {"port": None}, "x", {"port": 9000, "enabled": False}]}
    assert extra_service_ports(det, 8301) == {5173}
    assert extra_service_ports({}, 8301) == set()


def test_second_trial_waits_for_the_shared_port():
    leases, entered = PortLeases(), threading.Event()

    def second():
        with leases.hold({5173, 9000}):
            entered.set()

    with leases.hold({5173}):
        t = threading.Thread(target=second, daemon=True)
        t.start()
        assert not entered.wait(0.2)
    assert entered.wait(2)
    t.join(2)


def test_lease_is_released_after_an_error():
    leases = PortLeases()
    with pytest.raises(RuntimeError), leases.hold({5173}):
        raise RuntimeError("deneme coktu")
    with leases.hold({5173}):
        pass
