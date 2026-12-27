"""Fix #936: izlenen monorepo uygulamasi (workspace uyesi) da kardes arka uc kuralindan gecer; build'li yan servis pull edilmez.

Kanit (opennavo/OpenNavo, b30d195, results.jsonl:2295): koku `pnpm` calisma alani olan depoda algilayici `apps/web`i secti ve
`detector.py` workspace yolundan `sibling_backend_service`i (#411/#916/#917) hic cagirmadan dondu; yalniz nuxt acildi,
`nuxt.config.ts:138` `apiBase: http://localhost:8080` ulasilamadi ve SSR 503 verdi. Ayrica `ops/docker-compose.dev.yml` minio'su
`image: opennavo-minio:dev` + `build:` (son asama distroless) oldugu icin `docker run` pull access denied ile dustu.
Testler ag, surec ve Docker kullanmaz; tmp_path icinde calisir.
"""
import json
import shutil
from types import SimpleNamespace

import pytest

from backend.services import go_schema_step, sidecars
from backend.services.detector import StackDetector

NUXT = "export default defineNuxtConfig({ runtimeConfig: { public: { apiBase: 'http://localhost:8080/api/v1' } } })\n"
LISTENER = 'package api\n\nimport "net/http"\n\nfunc Main() { _ = (&http.Server{Addr: ":8080"}).ListenAndServe() }\n'
QUIET = "package tool\n\nfunc Main() {}\n"
SERVER_MJS = ("case 'migrate':\n  run('go', ['run', './cmd/migrate', 'up'], 'apps/server', env());\n  return;\n"
              "case 'seed':\n  run('go', ['run', './cmd/seed'], 'apps/server', env());\n  return;\n")
COMPOSE = """services:
  postgres:
    image: acme-postgres:dev
    build:
      context: ../apps/server
      dockerfile: ../../ops/Dockerfile
      target: postgres
    environment:
      POSTGRES_DB: acme
    ports:
      - '127.0.0.1:55432:5432'
  minio:
    image: acme-minio:dev
    pull_policy: build
    build:
      context: ../apps/server
      dockerfile: ../../ops/Dockerfile
      target: minio
    ports:
      - '127.0.0.1:9000:9000'
"""
DOCKERFILE = ("FROM golang:1.27-alpine AS helpers\nFROM postgres:18 AS postgres\n"
              "FROM gcr.io/distroless/static-debian12:nonroot AS minio\n")


def _main(pkg: str) -> str:
    return f'package main\n\nimport "example.test/server/internal/cli/{pkg}"\n\nfunc main() {{ {pkg}.Main() }}\n'


def _repo(root, nuxt: str = NUXT, with_compose: bool = True):
    files = {
        "package.json": json.dumps({"name": "root", "private": True, "scripts": {"build": "pnpm -r build"}}),
        "pnpm-workspace.yaml": "packages:\n  - 'apps/web'\n", "pnpm-lock.yaml": "lockfileVersion: '9.0'\n",
        "apps/web/package.json": json.dumps({"name": "@acme/web", "scripts": {"dev": "nuxt dev --port 3000"},
                                              "dependencies": {"nuxt": "^4.0.0"}}),
        "apps/web/nuxt.config.ts": nuxt,
        "apps/server/go.mod": "module example.test/server\n\ngo 1.22\n", "apps/server/go.sum": "",
        "apps/server/.env.example": "HTTP_ADDR=:8080\nDATABASE_URL=postgres://u:p@localhost:55432/db\n",
        "apps/server/cmd/api/main.go": _main("api"), "apps/server/internal/cli/api/api.go": LISTENER,
        "apps/server/cmd/migrate/main.go": _main("migrate"), "apps/server/internal/cli/migrate/migrate.go": QUIET,
        "apps/server/cmd/seed/main.go": _main("seed"), "apps/server/internal/cli/seed/seed.go": QUIET,
        "tooling/scripts/tasks/server.mjs": SERVER_MJS,
    }
    if with_compose:
        files |= {"ops/docker-compose.dev.yml": COMPOSE, "ops/Dockerfile": DOCKERFILE}
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


@pytest.fixture(autouse=True)
def _docker_only(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: "docker" if name == "docker" else None)


def test_workspace_app_gets_the_sibling_go_backend(tmp_path):
    info = StackDetector().analyze(_repo(tmp_path), 3000)
    assert [(s["role"], s["port"], s["working_dir"]) for s in info.services][0] == ("backend", 8080, "apps/server")
    web = info.services[-1]
    assert web["working_dir"] == "apps/web" and web["run_command"] == "pnpm run dev"
    assert "go run ./cmd/api" in info.services[0]["run_command"]
    assert any("Fix #916b" in n for n in info.detected_files)


def test_migrate_and_seed_steps_follow_from_that_backend(tmp_path):
    _repo(tmp_path)
    steps = go_schema_step.plan("go run ./cmd/api", tmp_path, tmp_path / "apps" / "server")
    assert [s.command for s in steps] == ["go run ./cmd/migrate up", "go run ./cmd/seed"]


def test_without_a_signal_the_plan_is_unchanged(tmp_path):
    info = StackDetector().analyze(_repo(tmp_path, nuxt="export default defineNuxtConfig({})\n"), 3000)
    assert [s["working_dir"] for s in info.services] == ["apps/web"] and info.run_command == "pnpm run dev"
    assert not any("Fix #916" in n or "Fix #411" in n for n in info.detected_files)


def test_two_api_ports_stay_unguessed(tmp_path):
    two = "export default defineNuxtConfig({ runtimeConfig: { public: { apiBase: 'http://localhost:8080', authApi: 'http://localhost:9999' } } })\n"
    info = StackDetector().analyze(_repo(tmp_path, nuxt=two), 3000)
    assert [s["working_dir"] for s in info.services] == ["apps/web"]


def test_local_build_only_service_is_flagged_and_infra_build_is_not(tmp_path):
    _repo(tmp_path)
    by = {s["name"]: s for s in sidecars.infra_services(tmp_path)}
    assert by["minio"].get("local_build_only") is True and "build" not in by["minio"]
    assert not by["postgres"].get("local_build_only") and by["postgres"]["image"] == "postgres:18"


@pytest.mark.parametrize("svc,base,expected", [
    ({"image": "acme-minio:dev", "build": "."}, "acme-minio", True),
    ({"image": "redis", "build": "."}, "redis", False),          # tam resmi ad: eskisi gibi
    ({"image": "ghcr.io/acme/minio:1", "build": "."}, "minio", False),  # kayit yolu: eskisi gibi
    ({"image": "acme-minio:dev"}, "acme-minio", False),          # build: yok: eskisi gibi
    ({"image": "${IMG}", "build": "."}, "${img}", False),        # degisken: tahmin yok
])
def test_local_build_only_rule(svc, base, expected):
    assert sidecars.local_build_only(svc, base) is expected


def test_start_pod_never_runs_the_local_build_only_image(monkeypatch, tmp_path):
    _repo(tmp_path)
    calls, logs = [], []

    def fake(args, timeout=0):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sidecars, "_docker", fake)
    monkeypatch.setattr(sidecars, "_RESERVED_HOST_PORTS", set())
    monkeypatch.setattr(sidecars, "_wait_in_pod", lambda *a: True)
    sidecars.start_pod(tmp_path, sidecars.infra_services(tmp_path), [(8080, 8080)], logs.append)
    assert not any("acme-minio:dev" in a for c in calls for a in c)
    assert any("acme-minio:dev" in l and "Fix #936" in l and "atlandı" in l for l in logs)
    assert any("postgres:18" in a for c in calls for a in c)
