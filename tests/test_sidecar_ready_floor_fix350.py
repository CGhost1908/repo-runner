"""Fix #350: a sidecar port is probed at least once (READY_FLOOR_S) even when an earlier unreachable sidecar exhausted
the shared readiness deadline (RAWeb: minio never came up, redis was then reported "not reachable" with its own log
saying "Ready to accept connections" and no probe made). Offline: docker and sleep are faked."""
import subprocess
import time

from backend.services import sidecars


def _fake_docker(results):
    calls = []

    def fake(args, timeout=0):
        calls.append(args)
        return subprocess.CompletedProcess(args, results(len(calls)), "", "")
    return fake, calls


def test_expired_shared_deadline_still_probes_once(monkeypatch):
    fake, calls = _fake_docker(lambda n: 0)
    monkeypatch.setattr(sidecars, "_docker", fake)
    expired = time.time() - 5
    assert sidecars._wait_in_pod("pod", 6379, expired) is True
    assert len(calls) == 1 and calls[0][:2] == ["exec", "pod"]


def test_unreachable_port_still_ends_after_the_floor(monkeypatch):
    fake, calls = _fake_docker(lambda n: 1)
    monkeypatch.setattr(sidecars, "_docker", fake)
    monkeypatch.setattr(sidecars, "READY_FLOOR_S", 0.05)
    real_sleep = time.sleep
    monkeypatch.setattr(sidecars.time, "sleep", lambda s: real_sleep(0.01))
    assert sidecars._wait_in_pod("pod", 6379, time.time() - 5) is False
    assert len(calls) >= 1


def test_ample_deadline_is_not_shortened(monkeypatch):
    fake, calls = _fake_docker(lambda n: 0 if n >= 3 else 1)
    monkeypatch.setattr(sidecars, "_docker", fake)
    monkeypatch.setattr(sidecars, "READY_FLOOR_S", 0.0)
    monkeypatch.setattr(sidecars.time, "sleep", lambda s: None)
    assert sidecars._wait_in_pod("pod", 3306, time.time() + 60) is True
    assert len(calls) == 3
