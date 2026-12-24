"""Fix #624: CI `services:` tanimindan yan servis (ikp4success/shopasource 920b55a). Docker ve ag yok."""
import asyncio
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import ci_services_sidecar as ci
from backend.services import named_env_retry as mer
from backend.services import sidecars

# deponun ci.yml, support.py kesitleri ve 920b55a gunlugunun son satirlari
CI = """name: CI
on: push
jobs:
  build:
    runs-on: ubuntu-latest
    services:
      postgres:
        image: public.ecr.aws/docker/library/postgres:17
        env:
          POSTGRES_USER: admin
          POSTGRES_PASSWORD: admin
          POSTGRES_DB: shopasource
        ports:
        - 5432:5432
        options: >-
          --health-cmd pg_isready
    env:
      API_KEY: testkey
      ENV_CONFIGURATION: debug
      DB_USER: admin
      DB_PASS: admin
      DB_DOMAIN: localhost
      DB_PORT: 5432
      DB_NAME: shopasource
      SAVE_TO_DB: 0
    steps:
    - uses: actions/checkout@v4
"""
SOURCE = "import os\nURL = f\"postgresql://{os.environ['DB_USER']}:{os.environ['DB_PASS']}@{os.environ['DB_DOMAIN']}:{os.environ['DB_PORT']}\"\n"
ENV_MISSING = ['  File "/support.py", line 102, in apply_fallback', '    raise Exception("ENV_CONFIGURATION is required.")',
               "Exception: ENV_CONFIGURATION is required."]
DB_MISSING = ['  File "/support.py", line 99, in apply_fallback', "KeyError: 'DB_USER'"]  # support.py:99 os.environ['DB_USER']
CONNECTION = {"DB_USER": "admin", "DB_PASS": "admin", "DB_DOMAIN": "127.0.0.1", "DB_PORT": "5432", "DB_NAME": "shopasource"}


def _repo(root, workflow=CI, source=SOURCE, **files):
    (root / ".github" / "workflows").mkdir(parents=True)
    (root / ".github" / "workflows" / "ci.yml").write_text(workflow, encoding="utf-8")
    (root / "support.py").write_text(source, encoding="utf-8")
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    return root


def test_missing_connection_name_brings_the_database_and_all_its_values_at_once(tmp_path):
    repo, run = _repo(tmp_path), {}
    env, source = mer.plan(run, DB_MISSING, repo, repo, True)
    assert env == {} and "services" in source and set(run[mer.RETRY_KEY][-1]) == set(CONNECTION)
    [svc] = ci.for_run(run, repo, [])
    assert svc["image"].endswith("postgres:17") and svc["app_env"] == CONNECTION and svc["port_pairs"] == [(5432, 5432)]
    assert "POSTGRES_PASSWORD=admin" in svc["env"]
    assert mer.plan(run, DB_MISSING, repo, repo, True) != (env, source)  # ikinci kez ayni plan yok
    cmd = sidecars.join_pod(["docker", "run", "--rm", "-p", "8301:10000", "-e", "PORT=10000", "rr_shopasource"], repo, [svc])
    assert "DB_DOMAIN=127.0.0.1" in cmd and "DB_PASS=admin" in cmd


def test_refused_connection_to_the_service_port_also_counts(tmp_path):
    repo, run = _repo(tmp_path), {}
    line = 'connection to server at "localhost" (127.0.0.1), port 5432 failed: Connection refused'
    assert mer.plan(run, [line], repo, repo, False) is not None and run[ci.ACTIVE_KEY]
    assert ci.plan({}, [line.replace("5432", "8080")], [], repo) is None


@pytest.mark.parametrize("change", [
    {"docker-compose.yml": "services:\n  web:\n    build: .\n"},
    {".env": "DB_DOMAIN=db.example.com\n"},  # kullanici/depo baska bir sunucu soyluyor
    {"workflow": CI.replace("POSTGRES_PASSWORD: admin", "POSTGRES_PASSWORD: ${{ secrets.PG }}")},
    {"workflow": CI.replace("postgres:17", "app-tests:1").replace("postgres:\n", "helper:\n")},
    {"source": "print('veritabani okunmuyor')\n"},
], ids=["compose", "env-baska-sunucu", "gizli-parola", "altyapi-degil", "kaynak-okumuyor"])
def test_no_sidecar_when_the_ci_database_is_not_the_apps(tmp_path, change):
    repo, run = _repo(tmp_path, **change), {}
    assert ci.plan(run, DB_MISSING, ["DB_USER"], repo) is None and ci.ACTIVE_KEY not in run


def test_nothing_changes_before_the_app_fails(tmp_path):
    repo = _repo(tmp_path)
    assert sidecars.infra_services(repo) == [] and ci.for_run({}, repo, []) == [] and ci.for_run(None, repo, []) == []


def test_ports_expressions_and_unrelated_urls(tmp_path):
    workflow = """
env: {APP_URL: "http://localhost:3000", CI_SIFRE: s3}
jobs:
  test:
    services:
      db: {image: "postgres:16", env: {POSTGRES_PASSWORD: "${{ env.CI_SIFRE }}"}, ports: ["5433:5432"]}
      cache: {image: "redis:7", ports: ["6379/tcp"]}
    steps:
      - run: pytest
        env:
          DATABASE_URL: postgresql://postgres:s3@localhost:5433/postgres
          REDIS_URL: redis://cache:${{ job.services.cache.ports[6379] }}/0
          SENTRY_DSN: ${{ secrets.DSN }}
"""
    job = ci.find(_repo(tmp_path, workflow, "import dj_database_url\n"))
    assert job.connection == {"DATABASE_URL": "postgresql://postgres:s3@127.0.0.1:5432/postgres", "REDIS_URL": "redis://127.0.0.1:6379/0"}
    assert [s["name"] for s in job.services] == ["db", "cache"] and "POSTGRES_PASSWORD=s3" in job.services[0]["env"]


def test_pipeline_two_rounds_then_live(tmp_path, monkeypatch):
    """ENV_CONFIGURATION (#466), sonra veritabani + butun DB_* adlari tek turda."""
    repo, started, pods = _repo(tmp_path), [], []

    class Runner:
        def start(self, key, cmd, cwd, log_cb=None, extra_env=None):
            started.append(list(cmd))
            log = [ENV_MISSING, DB_MISSING, []][len(started) - 1]
            for ln in log:
                log_cb(ln)
            dead = 1 if log else None
            return SimpleNamespace(poll=lambda: dead, returncode=dead)

        def free_port(self, *a):
            return []

        def discover_listening_ports(self, key):
            return []

        def release_previous(self, key):
            return None

        def track_containers(self, key, names):
            return None

        async def check_health(self, port, timeout_seconds=5.0, run_id=None):
            return len(started) == 3

    monkeypatch.setattr(routes, "process_runner", Runner())
    monkeypatch.setattr(routes.repo_manager, "prepare_repo", lambda req, rid: repo)
    monkeypatch.setattr(routes.detector, "analyze", lambda d, port=0: SimpleNamespace(
        is_standard=True, ai_requirements=None, entrypoint=None, services=[], detected_files=[], framework="dockerfile",
        install_command=None, run_command="docker run --rm --name rr_shop_8301 -p 8301:10000 -e PORT=10000 rr_shopasource"))
    monkeypatch.setattr(routes.sidecars, "start_pod", lambda d, infra, ports, log: pods.append(infra) or ["pod"])
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda *a: True)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", lambda **k: None)
    runs = {"s": {"status": StatusEnum.CLONING, "logs": []}}
    monkeypatch.setattr(routes, "active_runs", runs)
    monkeypatch.setattr(routes, "broadcast_log", lambda rid, m: runs[rid]["logs"].append(m))
    asyncio.run(routes._execute_pipeline("s", RunRequest(port=8301)))
    assert len(started) == 3 and runs["s"]["is_healthy"] is True and len(pods) == 1
    assert "ENV_CONFIGURATION=debug" in started[1] and "--network" not in started[1]
    assert {f"{k}={v}" for k, v in CONNECTION.items()} | {"ENV_CONFIGURATION=debug"} <= set(started[2])
