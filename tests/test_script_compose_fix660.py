"""Fix #660: betik kendi compose'unu aciyorsa ayni port icin yan servis kurulmaz (shipkeepdev/shipkeep 380951c.log:192-201)."""
import asyncio
import json

import pytest

from backend.api import routes
from backend.services import script_compose, sidecars

DEV = ("pnpm dev:infra && pnpm dev:kek && pnpm prisma migrate deploy && pnpm dev:database-role && "
       "nx run-many -t serve dev-mail -p api web --parallel=3")
INFRA = "docker compose --project-directory . -f deploy/dev/compose.yml up -d --wait"
COMPOSE = """services:
  postgres:
    image: postgres:17
    ports: ['127.0.0.1:${SHIPKEEP_DEV_POSTGRES_PORT:-5432}:5432']
  registry:
    image: registry:3.1.4
    ports: ['127.0.0.1:${SHIPKEEP_DEV_REGISTRY_PORT:-5000}:5000']
  extra:
    image: redis:7
    profiles: [extra]
    ports: ['6379:6379']
"""
ENV = "DATABASE_URL=postgresql://shipkeep_app:shipkeep-dev-only@localhost:5432/shipkeep\nSHIPKEEP_DEV_POSTGRES_PORT=5432\n"


def _repo(path, infra=INFRA, dev=DEV):
    (path / "deploy" / "dev").mkdir(parents=True)
    (path / "deploy" / "dev" / "compose.yml").write_text(COMPOSE, encoding="utf-8")
    (path / "package.json").write_text(json.dumps({"scripts": {"dev": dev, "dev:infra": infra}}), encoding="utf-8")
    (path / ".env").write_text(ENV, encoding="utf-8")
    return path


def _start(monkeypatch, repo, cmd):
    started, logs = [], []
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda log: True)
    monkeypatch.setattr(routes.process_runner, "release_previous", lambda key: None)
    monkeypatch.setattr(sidecars, "start_pod", lambda d, infra, ports, log, **k: started.extend(s["name"] for s in infra) or [])
    out = asyncio.run(routes._start_sidecars_if_needed(cmd, "r660", repo, repo, logs.append))
    return out, started, "\n".join(logs)


def test_launch_flow_leaves_the_port_to_the_scripts_own_compose(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    assert [s["name"] for s in sidecars.infra_services(repo)] == ["postgres"]  # kural olmasa ikinci PostgreSQL acilirdi
    out, started, logs = _start(monkeypatch, repo, ["pnpm", "run", "dev"])
    assert started == [] and out == ["pnpm", "run", "dev"] and "Fix #660" in logs


def test_sidecar_stays_when_the_script_opens_no_compose(tmp_path, monkeypatch):
    repo = _repo(tmp_path, dev="nx run-many -t serve")
    assert _start(monkeypatch, repo, ["pnpm", "run", "dev"])[1] == ["postgres"]


@pytest.mark.parametrize("infra, ports", [
    (INFRA, {5432, 5000}),
    ("docker-compose -f deploy/dev/compose.yml up -d registry", {5000}),
    ("docker compose --file=deploy/dev/compose.yml --profile extra up -t 5 postgres", {5432}),
    ("docker compose -f deploy/dev/compose.yml down", set()),
    ("docker compose -f ../../secret.yml up", set()),
    ("docker compose up", set()),  # kokte compose yok
    ("echo docker compose up", set()),
])
def test_ports_are_read_from_the_command_the_script_runs(tmp_path, infra, ports):
    assert script_compose.owned_ports(["PORT=8301", "pnpm", "run", "dev"], _repo(tmp_path, infra), tmp_path) == ports


def test_containerised_app_and_self_calling_script_are_untouched(tmp_path):
    repo = _repo(tmp_path, infra="pnpm dev:infra")
    assert script_compose.owned_ports(["pnpm", "dev"], repo, repo) == set()
    assert script_compose.owned_ports(["docker", "run", "x", "sh", "-c", "pnpm dev"], repo, repo) == set()


def test_sidecar_on_another_port_is_kept(tmp_path):
    infra = [{"name": "postgres", "port_pairs": [(5432, 5432)]}, {"name": "redis", "port_pairs": [(6379, 6379)]}]
    assert script_compose.without_owned(infra, ["pnpm", "dev"], _repo(tmp_path), tmp_path, lambda m: None) == infra[1:]
