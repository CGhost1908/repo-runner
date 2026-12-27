"""Fix #871: calisma alani arka uc uyesi Redis istemcisi bildiriyorsa (env ornegi uyede) atilabilir yerel Redis yan servisi verilir."""
import json
from pathlib import Path

import pytest

from backend.services import sidecars


def _w(root: Path, rel: str, data) -> None:
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _repo(root: Path, env: str | None = "REDIS_URL=redis://default:redis@127.0.0.1:6379\nPORT=3333\n",
          deps: dict | None = None, dev_deps: dict | None = None, root_env: str = "SESSION_SECRET=\n") -> Path:
    _w(root, "package.json", {"name": "mono", "private": True, "scripts": {"dev": "turbo dev"}})
    _w(root, "pnpm-workspace.yaml", "packages:\n  - apps/*\n")
    _w(root, ".env.example", root_env)
    _w(root, "apps/backend/package.json", {"name": "api", "scripts": {"dev": "tsx watch src/main.ts"},
                                           "dependencies": {"@fastify/redis": "^7.1.0"} if deps is None else deps,
                                           "devDependencies": dev_deps or {}})
    _w(root, "apps/web/package.json", {"name": "web", "scripts": {"dev": "next dev"}})
    if env is not None:
        _w(root, "apps/backend/.env.example", env)
    return root


def _redis(root: Path):
    return [s for s in sidecars.infra_for(root, root) if "redis" in s["image"]]


def test_member_env_with_local_url_gives_redis_with_example_password(tmp_path):
    (r,) = _redis(_repo(tmp_path))
    assert r["image"] == "redis:7-alpine" and r["port_pairs"] == [(6379, 6379)] and r["env_loopback"] is True
    assert r["command"] == ["redis-server", "--requirepass", "redis"]


def test_member_without_any_redis_address_gets_plain_default_redis(tmp_path):
    (r,) = _redis(_repo(tmp_path, env="PORT=3333\n"))
    assert r["command"] == [] and r["port_pairs"] == [(6379, 6379)]


def test_member_without_env_example_gets_plain_default_redis(tmp_path):
    assert len(_redis(_repo(tmp_path, env=None))) == 1


def test_local_non_default_port_follows_example(tmp_path):
    (r,) = _redis(_repo(tmp_path, env="REDIS_URL=redis://127.0.0.1:6380\n"))
    assert r["port_pairs"] == [(6380, 6379)]


@pytest.mark.parametrize("kw", [
    {"env": "REDIS_URL=rediss://user:pw@cache.example.com:6380\n"},   # uzak adres: insan girdisi
    {"env": "REDIS_HOST=redis.internal.example\n"},                   # uzak host
    {"deps": {"express": "^5"}},                                      # Redis istemcisi yok
    {"deps": {}, "dev_deps": {"ioredis": "^5"}},                      # yalniz devDependencies
])
def test_without_signal_no_redis_sidecar(tmp_path, kw):
    assert _redis(_repo(tmp_path, **kw)) == []


def test_not_a_workspace_root_unchanged(tmp_path):
    _w(tmp_path, "package.json", {"name": "solo", "dependencies": {"ioredis": "^5"}})
    assert sidecars.infra_for(tmp_path, tmp_path) == []


def test_existing_redis_service_is_not_duplicated(tmp_path):
    root = _repo(tmp_path)
    _w(root, "docker-compose.yml", "services:\n  cache:\n    image: redis:7\n    ports: ['6379:6379']\n")
    assert len(_redis(root)) == 1
