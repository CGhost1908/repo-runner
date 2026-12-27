"""Fix #48: password-less compose DB sidecars get a fixed local-only auth default; pod ports bind to 127.0.0.1.
No real docker or network: subprocess.run, socket and the docker/wait helpers are monkeypatched."""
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


def _infra(tmp_path, image: str, env_yaml: str = "", ports_yaml: str = '      - "5434:5432"\n'):
    body = f"services:\n  db:\n    image: {image}\n"
    if env_yaml:
        body += f"    environment:\n{env_yaml}"
    body += f"    ports:\n{ports_yaml}"
    (tmp_path / "docker-compose.yml").write_text(body, encoding="utf-8")
    return sidecars.infra_services(tmp_path)


@pytest.mark.parametrize("image,env_yaml,expected", [
    ("postgres:9.5", "", ["POSTGRES_HOST_AUTH_METHOD=trust"]),
    ("postgis/postgis:15-3.4", "", ["POSTGRES_HOST_AUTH_METHOD=trust"]),
    ("postgres:9.5", "      POSTGRES_PASSWORD: x\n", []),
    ("postgres:9.5", "      POSTGRES_HOST_AUTH_METHOD: md5\n", []),
    ("mysql:8", "", ["MYSQL_ALLOW_EMPTY_PASSWORD=yes"]),
    ("mysql:8", "      MYSQL_ROOT_PASSWORD: secret\n", []),
    ("mariadb:11", "", ["MARIADB_ALLOW_EMPTY_ROOT_PASSWORD=yes"]),
    ("mariadb:11", "      MARIADB_ROOT_PASSWORD: secret\n", []),
    ("mariadb:11", "      MYSQL_ROOT_PASSWORD: secret\n", []),  # MYSQL_* names still honored by mariadb images
    ("redis:7", "", []),
    ("mongo:7", "", []),
])
def test_auth_defaults(tmp_path, image, env_yaml, expected):
    svc = _infra(tmp_path, image, env_yaml)[0]
    assert svc["auth_defaults"] == expected
    for kv in expected:
        assert kv in svc["env"]


def test_list_form_env(tmp_path):
    svc = _infra(tmp_path, "postgres:9.5", "      - POSTGRES_USER=u\n      - POSTGRES_DB=d\n")[0]
    assert svc["env"] == ["POSTGRES_USER=u", "POSTGRES_DB=d", "POSTGRES_HOST_AUTH_METHOD=trust"]
    svc = _infra(tmp_path, "postgres:9.5", "      - POSTGRES_USER=u\n      - POSTGRES_PASSWORD=p\n")[0]
    assert svc["auth_defaults"] == []


def test_unresolved_password_counts_as_unset(tmp_path):
    svc = _infra(tmp_path, "postgres:9.5", "      POSTGRES_PASSWORD: ${PG_PASS}\n")[0]
    assert svc["auth_defaults"] == ["POSTGRES_HOST_AUTH_METHOD=trust"]
    assert not any("${" in e for e in svc["env"])


def test_helper_compares_key_and_ignores_empty_values():
    # a value that merely contains the key name must not count as setting it
    assert sidecars._default_auth_env("postgres", ["POSTGRES_USER=POSTGRES_PASSWORD"]) == ["POSTGRES_HOST_AUTH_METHOD=trust"]
    # Fix #611: the image itself refuses an empty password ("superuser password is not specified")
    assert sidecars._default_auth_env("postgres", ["POSTGRES_PASSWORD="]) == ["POSTGRES_HOST_AUTH_METHOD=trust"]


@pytest.fixture
def fake_docker(monkeypatch):
    calls = []

    def run(argv, **kw):
        assert kw.get("timeout"), f"subprocess call without timeout: {argv}"
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    def no_socket(*a, **kw):
        raise AssertionError("no real network in tests")

    monkeypatch.setattr(sidecars.subprocess, "run", run)
    monkeypatch.setattr(sidecars.socket, "create_connection", no_socket)
    monkeypatch.setattr(sidecars, "_wait_port", lambda port, deadline: False)  # host ports free
    monkeypatch.setattr(sidecars, "_wait_in_pod", lambda pod, port, deadline: True)
    monkeypatch.setattr(sidecars.time, "sleep", lambda s: None)
    return calls


def test_start_pod_binds_loopback_and_logs(tmp_path, fake_docker):
    infra = _infra(tmp_path, "postgres:9.5")
    logs = []
    sidecars.start_pod(tmp_path, infra, [], log=logs.append)  # native app: sidecar ports published (Fix #212)
    pod_run = next(c for c in fake_docker if c[1] == "run" and "sleep" in c)
    pubs = [pod_run[i + 1] for i, t in enumerate(pod_run) if t == "-p"]
    assert "127.0.0.1:5434:5432" in pubs
    assert "5434:5432" not in pubs
    assert not any("0.0.0.0" in p for p in pubs) and all(p.startswith("127.0.0.1:") for p in pubs)
    sidecar_run = next(c for c in fake_docker if c[1] == "run" and "postgres:9.5" in c)
    assert "POSTGRES_HOST_AUTH_METHOD=trust" in sidecar_run
    assert any(m == "[SIDECAR] db parola tanımsız; yalnız yerel pod için POSTGRES_HOST_AUTH_METHOD=trust eklendi"
               for m in logs)
    assert any("127.0.0.1" in m and "LAN" in m for m in logs)


def test_no_auth_log_when_password_set(tmp_path, fake_docker):
    infra = _infra(tmp_path, "postgres:9.5", "      POSTGRES_PASSWORD: x\n")
    logs = []
    sidecars.start_pod(tmp_path, infra, [], log=logs.append)
    assert not any("parola tanımsız" in m for m in logs)


def test_published_ports_accepts_ip_prefix():
    cmd = ["docker", "run", "-p", "127.0.0.1:8152:8080", "-p", "9000:90/tcp", "-p", "[::1]:7000:70", "img"]
    assert sidecars.published_ports(cmd) == [(8152, 8080), (9000, 90), (7000, 70)]
