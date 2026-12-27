"""Fix #916a: on yuzun API adresi cerceve yapilandirmasindan da okunur (nuxt runtimeConfig, vite proxy, .env.example).

Kanit (opennavo/OpenNavo): `apps/web/nuxt.config.ts:138` runtimeConfig `apiBase: 'http://localhost:8080/api/v1'`; package.json
betiginde adres yok. Tek port ve compose eslemesi (#411) degismez. Testler ag kullanmaz, tmp_path icinde calisir.
"""
import json
import shutil
from pathlib import Path

import pytest

from backend.services.sibling_backend import sibling_backend_service

COMPOSE = """services:
  api:
    build:
      context: ./server
    ports:
      - "8080:8080"
  cache:
    image: redis:7
    ports:
      - "6379:6379"
"""
NUXT = """export default defineNuxtConfig({
  runtimeConfig: {
    public: {
      apiBase: 'http://localhost:8080/api/v1',
      siteUrl: 'http://localhost:3000',
      cdnBase: 'http://localhost:9000/assets',
    },
  },
})
"""
FRONTEND = {"working_dir": "web", "run_command": "npm run dev", "port": 3000}


@pytest.fixture(autouse=True)
def _docker_only(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: "docker" if name == "docker" else None)


def _repo(root: Path, files: dict[str, str], compose: str = COMPOSE) -> None:
    base = {
        "docker-compose.yml": compose,
        "server/go.mod": "module example.test/server\n\ngo 1.22\n\nrequire github.com/gin-gonic/gin v1.9.1\n",
        "server/go.sum": "",
        "server/main.go": 'package main\n\nimport "github.com/gin-gonic/gin"\n\nfunc main() { _ = gin.Default().Run() }\n',
        "web/package.json": json.dumps({"name": "web", "scripts": {"dev": "nuxt dev"}}),
    }
    for rel, text in {**base, **files}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def test_nuxt_runtime_config_selects_the_single_compose_service(tmp_path):
    _repo(tmp_path, {"web/nuxt.config.ts": NUXT})
    svc = sibling_backend_service(tmp_path, FRONTEND)
    assert svc and (svc["role"], svc["port"], svc["working_dir"]) == ("backend", 8080, "server")
    assert "docker.sock" not in svc["run_command"]


def test_vite_proxy_target_and_env_example_are_signals(tmp_path):
    _repo(tmp_path, {"web/vite.config.ts": "export default { server: { proxy: { '/api': { target: 'http://127.0.0.1:8080' } } } }"})
    assert sibling_backend_service(tmp_path, FRONTEND)["working_dir"] == "server"
    (tmp_path / "web/vite.config.ts").unlink()
    (tmp_path / "web/.env.example").write_text("VITE_API_URL=http://localhost:8080/api\nVITE_TITLE=x\n", encoding="utf-8")
    assert sibling_backend_service(tmp_path, FRONTEND)["working_dir"] == "server"


def test_several_distinct_api_ports_give_none(tmp_path):
    two = NUXT.replace("cdnBase: 'http://localhost:9000/assets'", "authApi: 'http://localhost:9000/auth'")
    _repo(tmp_path, {"web/nuxt.config.ts": two})
    assert sibling_backend_service(tmp_path, FRONTEND) is None


def test_non_api_keys_and_missing_runtime_config_are_ignored(tmp_path):
    _repo(tmp_path, {"web/nuxt.config.ts": NUXT.replace("apiBase", "assetHost")})
    assert sibling_backend_service(tmp_path, FRONTEND) is None
    _repo(tmp_path, {"web/nuxt.config.ts": "const apiBase = 'x'\nexport default { apiBase: 'http://localhost:8080' }"})
    assert sibling_backend_service(tmp_path, FRONTEND) is None


def test_package_json_path_is_unchanged(tmp_path):
    _repo(tmp_path, {"web/package.json": json.dumps({"scripts": {"dev": "API=http://localhost:8080 next dev"}})})
    svc = sibling_backend_service(tmp_path, FRONTEND)
    assert svc and svc["port"] == 8080 and svc["working_dir"] == "server" and "Fix #411" in svc["note"]
    _repo(tmp_path, {"web/package.json": json.dumps({"scripts": {"dev": "next dev"}})})
    assert sibling_backend_service(tmp_path, FRONTEND) is None
