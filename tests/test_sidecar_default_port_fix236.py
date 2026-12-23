"""Fix #236: a compose database without `ports:` gets its well-known container port (readiness wait + host publish)."""
import subprocess
from pathlib import Path

from backend.services import sidecars


def _infra(tmp_path: Path, body: str) -> list[dict]:
    (tmp_path / "docker-compose.yml").write_text(body, encoding="utf-8")
    return sidecars.infra_services(tmp_path)


def test_portless_services_get_default_ports(tmp_path):
    out = _infra(tmp_path, "services:\n  db:\n    image: postgres:18-alpine\n  r:\n    image: redis:7\n"
                           "  m:\n    image: mariadb:10\n  c:\n    image: memcached\n")
    assert [s["port_pairs"] for s in out] == [[(5432, 5432)], [(6379, 6379)], [(3306, 3306)], [(11211, 11211)]]


def test_declared_ports_are_kept_exactly(tmp_path):
    out = _infra(tmp_path, 'services:\n  db:\n    image: postgres:16\n    ports:\n      - "5434:5432"\n')
    assert out[0]["port_pairs"] == [(5434, 5432)]


def test_unknown_infra_without_ports_stays_portless(tmp_path):
    out = _infra(tmp_path, "services:\n  q:\n    image: rabbitmq:3\n")
    assert out[0]["port_pairs"] == [] and out[0]["ports"] == []


def test_native_app_publishes_default_port_on_loopback(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(sidecars, "_docker", lambda args, timeout=30: calls.append(args) or subprocess.CompletedProcess(args, 0, "", ""))
    monkeypatch.setattr(sidecars, "_wait_in_pod", lambda *a, **k: True)
    monkeypatch.setattr(sidecars, "_wait_port", lambda *a, **k: False)
    svc = _infra(tmp_path, "services:\n  db:\n    image: postgres:18-alpine\n")
    sidecars.start_pod(tmp_path, svc, [], None)
    pod_run = next(c for c in calls if c[:2] == ["run", "-d"] and "alpine:3" in c)
    assert "127.0.0.1:5432:5432" in pod_run
