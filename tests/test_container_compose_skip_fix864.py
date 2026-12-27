"""Fix #864 (shipkeepdev/shipkeep e056811, 14:42): `pnpm dev:infra` = `docker compose up` kapsayicida `sh: 1: docker: not found`."""
import asyncio

from backend.api import routes
from backend.services import script_compose, sidecars
from tests.test_script_compose_fix660 import _repo

SCRIPT = ("corepack enable && [ -f node_modules/.rr_linux ] || (((pnpm install 2>&1 && touch /tmp/rr_pm.ok) | tee /tmp/rr_pm.log) "
          "&& touch node_modules/.rr_linux) && pnpm run dev --host 0.0.0.0")
CMD = ["docker", "run", "--rm", "--name", "rr_x_8301", "-p", "8301:8301", "-w", "/app/", "node:22", "sh", "-c", SCRIPT]
PG = [{"name": "postgres", "port_pairs": [(5432, 5432)]}]


def test_compose_up_step_is_skipped_when_our_sidecar_owns_the_port(tmp_path):
    repo, logs = _repo(tmp_path), []
    out = script_compose.with_compose_skipped(CMD, PG, repo, repo, logs.append)
    assert out[:-1] == CMD[:-1] and out[-1].endswith(SCRIPT) and out[-1].startswith("printf '#!/bin/sh")
    assert "> /usr/local/bin/docker" in out[-1] and "Fix #864" in logs[0]


def test_no_signal_leaves_the_command_identical(tmp_path):
    repo = _repo(tmp_path)
    keep = lambda c, i, d=repo: script_compose.with_compose_skipped(c, i, d, repo, lambda m: None)
    assert keep(CMD, []) == CMD  # yan servis yok
    assert keep(CMD, [{"name": "redis", "port_pairs": [(6379, 6379)]}]) == CMD  # compose'un portu bizde yok
    assert keep(["pnpm", "run", "dev"], PG) == ["pnpm", "run", "dev"]  # kapsayicisiz
    other = _repo(tmp_path / "o", dev="nx run-many -t serve")
    assert script_compose.with_compose_skipped(CMD, PG, other, other, lambda m: None) == CMD  # betik compose acmiyor
    down = _repo(tmp_path / "d", infra="docker compose -f deploy/dev/compose.yml up -d && docker compose -f deploy/dev/compose.yml down")
    assert script_compose.with_compose_skipped(CMD, PG, down, down, lambda m: None) == CMD  # `up` olmayan compose cagrisi var
    done = script_compose.with_compose_skipped(CMD, PG, repo, repo, lambda m: None)
    assert script_compose.with_compose_skipped(done, PG, repo, repo, lambda m: None) == done  # iki kez eklenmez


def test_launch_flow_installs_the_shim_into_the_container_script(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda log: True)
    monkeypatch.setattr(routes.process_runner, "release_previous", lambda key: None)
    monkeypatch.setattr(routes.process_runner, "track_containers", lambda *a, **k: None)
    monkeypatch.setattr(sidecars, "start_pod", lambda d, infra, ports, log, **k: ["pod"])
    logs = []
    out = asyncio.run(routes._start_sidecars_if_needed(list(CMD), "r864", repo, repo, logs.append))
    assert out[-1].startswith("printf '#!/bin/sh") and out[-1].endswith(SCRIPT) and "--network" in out
    assert any("Fix #864" in m for m in logs)
