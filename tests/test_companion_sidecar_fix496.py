"""Fix #496: on yuzun compose'ta tanimli kendi arka ucu pod'da derlenip veritabanindan sonra baslatilir."""
import asyncio
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.services import companion_sidecar, sidecars

# klinux/gocdnext docker-compose.yml kesiti
GOCDNEXT = """services:
  postgres:
    image: postgres:16-alpine
    environment: {POSTGRES_USER: gocdnext, POSTGRES_PASSWORD: gocdnext, POSTGRES_DB: gocdnext}
    ports: ["5432:5432"]
  server:
    build: {context: ., dockerfile: server/Dockerfile}
    depends_on: {postgres: {condition: service_healthy}}
    environment:
      GOCDNEXT_DATABASE_URL: postgres://gocdnext:gocdnext@postgres:5432/gocdnext?sslmode=disable
      GOCDNEXT_HTTP_ADDR: "${GOCDNEXT_HTTP_ADDR:-:8153}"
    volumes: ["artifacts:/var/lib/gocdnext/artifacts"]
    ports: ["8153:8153", "8154:8154"]
  agent:
    build: {context: ., dockerfile: agent/Dockerfile}
    depends_on: [server]
    volumes: ["/var/run/docker.sock:/var/run/docker.sock"]
  web:
    build: {context: ./web}
    depends_on: [server]
    environment:
      NEXT_PUBLIC_API_URL: "${NEXT_PUBLIC_API_URL:-http://localhost:8153}"
    ports: ["3000:3000"]
"""
# euanwm/OpenWeightlifting docker-compose.yml kesiti
OWL = """services:
  backend:
    build: {context: ./server}
    expose: ["8080"]
    ports: ["8080:8080"]
    environment: [HOSTNAME=backend, PORT=8080]
    command: local
  client:
    build:
      context: ./web
      args: ["API=http://backend:8080"]
    depends_on: [backend]
"""


def _repo(tmp_path, text=GOCDNEXT):
    for d in ("web", "server", "agent"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "Dockerfile").write_text("FROM alpine:3.20\n", encoding="utf-8")
    (tmp_path / "web" / "package.json").write_text("{}", encoding="utf-8")
    (tmp_path / "docker-compose.yml").write_text(text, encoding="utf-8")
    return tmp_path


def test_server_is_a_companion_but_the_docker_sock_agent_is_not(tmp_path):
    repo = _repo(tmp_path)
    (svc,) = companion_sidecar.services(repo / "web", repo)
    assert svc["name"] == "server" and svc["port_pairs"] == [(8153, 8153), (8154, 8154)]
    assert "GOCDNEXT_HTTP_ADDR=:8153" in svc["env"] and svc["app_env"] == {"NEXT_PUBLIC_API_URL": "http://127.0.0.1:8153"}


def test_build_argument_url_and_command(tmp_path):
    repo = _repo(tmp_path, OWL)
    (svc,) = companion_sidecar.services(repo / "web", repo)
    assert svc["name"] == "backend" and svc["command"] == ["local"] and svc["app_env"] == {"API": "http://127.0.0.1:8080"}


@pytest.mark.parametrize("old,new", [
    ('    volumes: ["artifacts:/var/lib/gocdnext/artifacts"]', "    privileged: true"),
    ('    volumes: ["artifacts:/var/lib/gocdnext/artifacts"]', '    volumes: ["/etc:/host"]'),
    ("depends_on: {postgres: {condition: service_healthy}}", "depends_on: [agent]"),
    ("dockerfile: server/Dockerfile", "dockerfile: missing/Dockerfile"),
    ("context: ., dockerfile: server/Dockerfile", "context: ../.., dockerfile: server/Dockerfile")])
def test_unsafe_or_unclear_service_is_not_started(tmp_path, old, new):
    assert old in GOCDNEXT
    repo = _repo(tmp_path, GOCDNEXT.replace(old, new))
    assert companion_sidecar.services(repo / "web", repo) == []


def test_backend_folder_or_root_run_gets_no_companion(tmp_path):
    repo = _repo(tmp_path)
    assert companion_sidecar.services(repo / "server", repo) == [] and companion_sidecar.services(repo, repo) == []


def _fake_docker(monkeypatch, build_rc=0):
    calls = []

    def fake(args, timeout=0):
        calls.append(args)
        return SimpleNamespace(returncode=build_rc if args[0] == "build" else 0, stdout="", stderr="")

    monkeypatch.setattr(sidecars, "_docker", fake)
    monkeypatch.setattr(sidecars, "_RESERVED_HOST_PORTS", set())  # surec ici port kaydi baska testlere sizmasin
    monkeypatch.setattr(sidecars, "_POD_PORT_MAPS", {})
    monkeypatch.setattr(sidecars, "_wait_in_pod", lambda pod, port, deadline: calls.append(["ready", port]) or True)
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda log: True)
    monkeypatch.setattr(routes.process_runner, "release_previous", lambda key: None)
    monkeypatch.setattr(routes.process_runner, "track_containers", lambda key, names: None)
    return calls


def test_wired_companion_starts_after_the_database_is_ready(monkeypatch, tmp_path):
    repo, calls, logs = _repo(tmp_path), _fake_docker(monkeypatch), []
    cmd = asyncio.run(routes._start_sidecars_if_needed(["pnpm", "dev"], "r496", repo / "web", repo, logs.append))
    server = next(i for i, c in enumerate(calls) if c[0] == "run" and any(str(a).endswith("_server:local") for a in c))
    assert calls.index(["ready", 5432]) < server < calls.index(["ready", 8153])
    pod = next(c for c in calls if c[0] == "run" and "sleep" in c)
    assert "server:0.0.0.0" in pod and "postgres:127.0.0.1" in pod  # HOSTNAME=<servis adi> dinleyen arka uc tum arayuzleri dinler
    assert "NEXT_PUBLIC_API_URL=http://127.0.0.1:8153" in cmd and cmd[-2:] == ["pnpm", "dev"]
    assert not any("docker.sock" in str(c) or "-v" in c for c in calls)


def test_failed_build_only_skips_the_companion(monkeypatch, tmp_path):
    repo, calls, logs = _repo(tmp_path), _fake_docker(monkeypatch, build_rc=1), []
    asyncio.run(routes._start_sidecars_if_needed(["pnpm", "dev"], "r496", repo / "web", repo, logs.append))
    assert any(c[0] == "run" and "postgres:16-alpine" in c for c in calls)
    assert not any(c[0] == "run" and "server" in str(c[-1]) for c in calls) and any("derlenemedi" in line for line in logs)


def test_multi_service_run_does_not_start_a_second_backend():
    from pathlib import Path
    src = Path(routes.__file__).read_text(encoding="utf-8")
    assert "_start_sidecars_if_needed(cmd, proc_key, svc_dir, target_dir, log, companions=False, explicit_env=svc_extra_env)" in src
