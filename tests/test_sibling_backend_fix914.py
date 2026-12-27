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


# --- Fix #916b: compose P'yi yayimlamiyor; tek Go modulu, tek HTTP dinleyen cmd paketi, varsayilan port P ---
GO_MOD = "module example.test/server\n\ngo 1.22\n"
LISTENER = 'package api\n\nimport "net/http"\n\nfunc Main() { _ = (&http.Server{Addr: ":8080"}).ListenAndServe() }\n'
QUIET = "package tool\n\nfunc Main() {}\n"


def _main(pkg: str) -> str:
    return f'package main\n\nimport "example.test/server/internal/cli/{pkg}"\n\nfunc main() {{ {pkg}.Main() }}\n'


def _go_repo(root: Path, extra: dict[str, str] | None = None, nuxt: bool = True) -> None:
    files = {
        "apps/server/go.mod": GO_MOD, "apps/server/go.sum": "",
        "apps/server/.env.example": "HTTP_ADDR=:8080\nMETRICS_ADDR=:9090\nDATABASE_URL=postgres://u:p@localhost:5432/db\n",
        "apps/server/cmd/api/main.go": _main("api"), "apps/server/internal/cli/api/api.go": LISTENER,
        "apps/server/cmd/worker/main.go": _main("worker"), "apps/server/internal/cli/worker/worker.go": QUIET,
        "apps/server/cmd/migrate/main.go": _main("migrate"), "apps/server/internal/cli/migrate/migrate.go": QUIET,
        "apps/web/package.json": json.dumps({"name": "web", "scripts": {"dev": "nuxt dev"}}),
    }
    if nuxt:
        files["apps/web/nuxt.config.ts"] = NUXT
    files.update(extra or {})
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


WEB = {"working_dir": "apps/web", "run_command": "npm run dev", "port": 3000}


def test_single_http_main_module_is_backend_when_compose_does_not_publish(tmp_path):
    _go_repo(tmp_path)
    svc = sibling_backend_service(tmp_path, WEB)
    assert svc and (svc["role"], svc["port"], svc["working_dir"]) == ("backend", 8080, "apps/server")
    assert "go run ./cmd/api" in svc["run_command"] and "docker.sock" not in svc["run_command"]
    assert "migrate" not in svc["run_command"] and "seed" not in svc["run_command"]  # yalniz baslatma


def test_compose_with_unrelated_services_still_falls_back_to_go(tmp_path):
    _go_repo(tmp_path, {"docker-compose.yml": "services:\n  db:\n    image: postgres:16\n    ports:\n      - '5432:5432'\n"})
    assert sibling_backend_service(tmp_path, WEB)["working_dir"] == "apps/server"


def test_two_http_mains_give_none(tmp_path):
    _go_repo(tmp_path, {"apps/server/cmd/worker/main.go": _main("api")})
    assert sibling_backend_service(tmp_path, WEB) is None


def test_port_mismatch_and_second_module_give_none(tmp_path):
    _go_repo(tmp_path, {"apps/server/.env.example": "HTTP_ADDR=:7070\n",
                        "apps/server/internal/cli/api/api.go": LISTENER.replace(":8080", ":7070")})
    assert sibling_backend_service(tmp_path, WEB) is None
    _go_repo(tmp_path, {"apps/server/.env.example": "HTTP_ADDR=:8080\n",
                        "apps/server/internal/cli/api/api.go": LISTENER, "tools/go.mod": GO_MOD})
    assert sibling_backend_service(tmp_path, WEB) is None


def test_no_signal_keeps_commands_identical(tmp_path):
    from backend.services.detector import StackDetector
    _go_repo(tmp_path, nuxt=False)
    assert sibling_backend_service(tmp_path, WEB) is None
    before = StackDetector().analyze(tmp_path, 8301).services
    (tmp_path / "apps/server/cmd/worker/main.go").write_text(_main("api"), encoding="utf-8")  # ikinci dinleyici: yine sinyalsiz
    assert StackDetector().analyze(tmp_path, 8301).services == before
