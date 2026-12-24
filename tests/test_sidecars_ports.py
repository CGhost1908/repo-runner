"""Fix #47: compose port pairs (host, container), `-p host:container` on the pod, in-pod readiness.
No real docker or network: subprocess.run and the host-port probe are monkeypatched."""
import subprocess

import pytest

from backend.services import sidecars


@pytest.fixture(autouse=True)
def _reset_port_registry():
    sidecars._RESERVED_HOST_PORTS.clear()  # Fix #212: module-level reservations must not leak between tests
    sidecars._POD_PORT_MAPS.clear()
    yield
    sidecars._RESERVED_HOST_PORTS.clear()
    sidecars._POD_PORT_MAPS.clear()


def _compose(tmp_path, ports_yaml: str):
    (tmp_path / "docker-compose.yml").write_text(
        f"services:\n  postgres:\n    image: postgres:9.5\n    ports:\n{ports_yaml}", encoding="utf-8")
    return sidecars.infra_services(tmp_path)


@pytest.fixture
def fake_docker(monkeypatch):
    calls = []

    def run(argv, **kw):
        assert kw.get("timeout"), f"subprocess call without timeout: {argv}"
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(sidecars.subprocess, "run", run)
    monkeypatch.setattr(sidecars.time, "sleep", lambda s: None)
    return calls


def _publish_args(calls):
    pod_run = next(c for c in calls if c[1] == "run" and "sleep" in c)
    return [pod_run[i + 1] for i, t in enumerate(pod_run) if t == "-p"]


def test_host_container_pair_published_as_is(tmp_path, fake_docker, monkeypatch):
    infra = _compose(tmp_path, '      - "5434:5432"\n')
    assert infra[0]["port_pairs"] == [(5434, 5432)]
    monkeypatch.setattr(sidecars, "_wait_port", lambda port, deadline: False)  # host port free
    names = sidecars.start_pod(tmp_path, infra, [])  # native app: sidecar ports are published (Fix #212)
    pubs = _publish_args(fake_docker)
    # Fix #48: pod ports are bound to 127.0.0.1 (trust/empty-password sidecars must not reach the LAN)
    assert "127.0.0.1:5434:5432" in pubs and "127.0.0.1:5434:5434" not in pubs
    assert names[-1] == sidecars.pod_name(tmp_path)


def test_bare_port(tmp_path):
    assert _compose(tmp_path, '      - "5432"\n')[0]["port_pairs"] == [(5432, 5432)]


def test_dict_form(tmp_path):
    infra = _compose(tmp_path, "      - published: 5434\n        target: 5432\n")
    assert infra[0]["port_pairs"] == [(5434, 5432)] and infra[0]["ports"] == [5434]


def test_ip_and_protocol(tmp_path):
    assert _compose(tmp_path, '      - "127.0.0.1:5434:5432/tcp"\n')[0]["port_pairs"] == [(5434, 5432)]


def test_busy_host_port_moves_to_free_port(tmp_path, fake_docker, monkeypatch):
    infra = _compose(tmp_path, '      - "5434:5432"\n')
    monkeypatch.setattr(sidecars, "_wait_port", lambda port, deadline: port == 5434)  # something already on 5434
    logs = []
    sidecars.start_pod(tmp_path, infra, [], log=logs.append)
    # Fix #212: a taken host port is no longer dropped; the container port is published on another loopback port
    pubs = _publish_args(fake_docker)
    assert not any(":5434:" in p for p in pubs)
    assert len(pubs) == 1 and pubs[0].startswith("127.0.0.1:") and pubs[0].endswith(":5432")
    assert any("busy" in m for m in logs)


def test_readiness_probes_container_port_inside_pod(tmp_path, fake_docker, monkeypatch):
    infra = _compose(tmp_path, '      - "5434:5432"\n')
    monkeypatch.setattr(sidecars, "_wait_port", lambda port, deadline: False)
    logs = []
    sidecars.start_pod(tmp_path, infra, [], log=logs.append)
    probe = next(c for c in fake_docker if c[1] == "exec")
    assert probe[2] == sidecars.pod_name(tmp_path) and probe[-1] == "5432"
    assert any(":5432 (in pod) ready" in m for m in logs)


def test_not_ready_logs_sidecar_tail(tmp_path, monkeypatch):
    infra = _compose(tmp_path, '      - "5434:5432"\n')
    monkeypatch.setattr(sidecars, "_wait_port", lambda port, deadline: False)
    monkeypatch.setattr(sidecars, "READY_TIMEOUT_S", 0)
    monkeypatch.setattr(sidecars, "READY_FLOOR_S", 0)  # Fix #350: no probe budget at all -> not reachable
    calls = []

    def run(argv, **kw):
        assert kw.get("timeout")
        calls.append(argv)
        if argv[1] == "logs":
            return subprocess.CompletedProcess(argv, 0, "", "superuser password is not specified")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(sidecars.subprocess, "run", run)
    logs = []
    sidecars.start_pod(tmp_path, infra, [], log=logs.append)
    assert any("not reachable" in m for m in logs) and any("superuser password" in m for m in logs)


def test_docker_timeout_is_not_fatal(monkeypatch):
    def run(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    monkeypatch.setattr(sidecars.subprocess, "run", run)
    assert sidecars._docker(["exec", "x", "true"]).returncode == 124


def test_join_pod_and_published_ports_unchanged(tmp_path):
    infra = _compose(tmp_path, '      - "5434:5432"\n')
    cmd = ["docker", "run", "--rm", "-p", "8152:8080", "golang:1", "sh", "-c", "go run ./cmd/charond"]
    assert sidecars.published_ports(cmd) == [(8152, 8080)]
    joined = sidecars.join_pod(cmd, tmp_path, infra)
    assert joined[:4] == ["docker", "run", "--network", f"container:{sidecars.pod_name(tmp_path)}"]
    assert "-p" not in joined and joined[-4:] == ["golang:1", "sh", "-c", "go run ./cmd/charond"]
