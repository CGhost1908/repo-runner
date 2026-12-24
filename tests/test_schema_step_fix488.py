"""Fix #488: alembic / prisma gocu yalniz Runner'in kendi pod veritabaninda, sunucudan once bir kez."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.services import schema_step, sidecars

UVICORN = "uvicorn app.main:app --host 0.0.0.0 --port 8301"  # sentinel gunlugundeki komut
URL = "postgresql+asyncpg://sentinel:sentinel@localhost:5432/sentinel"


@pytest.fixture
def sentinel(tmp_path):
    svc = tmp_path / "backend"
    (svc / "alembic" / "versions").mkdir(parents=True)
    (svc / "alembic" / "versions" / "0001_init.py").write_text("", encoding="utf-8")
    (svc / "alembic.ini").write_text("[alembic]\nscript_location = alembic\n", encoding="utf-8")
    (svc / ".env").write_text(f"DATABASE_URL={URL}\nREDIS_URL=redis://localhost:6379/0\n", encoding="utf-8")
    (tmp_path / "Makefile").write_text("migrate:\n\tcd $(BACKEND) && uv run alembic upgrade head\n", encoding="utf-8")
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n  postgres:\n    image: postgres:19\n    environment: {POSTGRES_PASSWORD: sentinel}\n    ports: ['5432:5432']\n", encoding="utf-8")
    return tmp_path


def _prisma_repo(tmp_path, dev="turbo run dev"):
    api = tmp_path / "apps" / "api"
    (api / "prisma" / "migrations" / "2026_init").mkdir(parents=True)
    (api / "prisma" / "migrations" / "2026_init" / "migration.sql").write_text("", encoding="utf-8")
    (api / "prisma" / "schema.prisma").write_text('generator client {\n  provider = "prisma-client-js"\n}\n', encoding="utf-8")
    (api / "package.json").write_text(json.dumps({"name": "@g/api", "dependencies": {"prisma": "7", "@prisma/client": "7"}}), encoding="utf-8")
    (tmp_path / "package.json").write_text(json.dumps({"name": "g", "scripts": {"dev": dev}}), encoding="utf-8")
    (tmp_path / "pnpm-workspace.yaml").write_text("packages:\n  - 'apps/*'\n", encoding="utf-8")
    return tmp_path


def test_alembic_needs_declaration_versions_and_a_python_server(sentinel):
    svc = sentinel / "backend"
    assert schema_step.plan(UVICORN, sentinel, svc) == ("python -m alembic upgrade head", True)
    assert schema_step.plan("docker run x", sentinel, svc) is None and schema_step.plan("npm start", sentinel, svc) is None
    (sentinel / "Makefile").write_text("run:\n\tuvicorn\n", encoding="utf-8")
    assert schema_step.plan(UVICORN, sentinel, svc) is None


def test_prisma_member_package(tmp_path):
    repo = _prisma_repo(tmp_path)
    run = "PORT=8308 pnpm --filter @g/api exec prisma generate && pnpm run dev"
    assert schema_step.plan(run, repo, repo) == ("pnpm --filter @g/api exec prisma migrate deploy", False)


def test_prisma_already_migrating_is_left_alone(tmp_path):
    repo = _prisma_repo(tmp_path, dev="prisma migrate deploy && turbo run dev")
    assert schema_step.plan("pnpm run dev", repo, repo) is None


@pytest.mark.parametrize("declared,published,expected", [
    ({"DATABASE_URL": URL}, {5432: 55001}, {"DATABASE_URL": "postgresql+asyncpg://sentinel:sentinel@127.0.0.1:55001/sentinel"}),
    ({"DATABASE_URL": "postgres://u:p@db.example.com/x"}, {5432: 5432}, None),
    ({"DATABASE_URL": URL, "REPLICA_URL": "postgres://u:p@prod.example.com/x"}, {5432: 5432}, None),
    ({"DATABASE_URL": URL}, {}, None), ({"DATABASE_URL": URL}, {6379: 6379}, None), ({"X": "1"}, {5432: 5432}, None)])
def test_only_the_pods_own_published_port(declared, published, expected):
    assert schema_step.pinned_env(declared, published) == expected


def _step(monkeypatch, repo, port_output, rc=0):
    calls, logs = [], []
    monkeypatch.setattr(sidecars, "_docker", lambda args, timeout=0: SimpleNamespace(returncode=0, stdout=port_output, stderr=""))
    monkeypatch.setattr(routes.process_runner, "_containers", {"r488": [sidecars.pod_name(repo)]})
    monkeypatch.setattr(routes.subprocess, "run", lambda cmd, **kw: calls.append((cmd, kw)) or SimpleNamespace(returncode=rc, stdout="Running upgrade", stderr=""))
    asyncio.run(routes._schema_step("r488", UVICORN, repo / "backend", repo, None, {}, None, logs.append))
    return calls, logs


def test_step_runs_against_the_moved_port(monkeypatch, sentinel):
    calls, logs = _step(monkeypatch, sentinel, "5432/tcp -> 127.0.0.1:55001\n6379/tcp -> 127.0.0.1:6379\n")
    (cmd, kw), = calls
    assert cmd[1:] == ["-m", "alembic", "upgrade", "head"] and kw["cwd"] == str(sentinel / "backend")
    assert kw["env"]["DATABASE_URL"].endswith("@127.0.0.1:55001/sentinel")
    assert not any("sentinel:sentinel" in line for line in logs)


def test_step_is_skipped_when_the_pod_does_not_publish_the_port(monkeypatch, sentinel):
    assert _step(monkeypatch, sentinel, "")[0] == []


def test_step_is_skipped_without_a_pod(monkeypatch, sentinel):
    monkeypatch.setattr(sidecars, "pod_name", lambda d: "other")
    calls = []
    monkeypatch.setattr(routes.subprocess, "run", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(routes.process_runner, "_containers", {})
    asyncio.run(routes._schema_step("r488", UVICORN, sentinel / "backend", sentinel, None, {}, None, lambda m: None))
    assert calls == []


def test_failure_is_only_a_warning(monkeypatch, sentinel):
    _, logs = _step(monkeypatch, sentinel, "5432/tcp -> 127.0.0.1:5432\n", rc=1)
    assert any("[WARNING]" in line for line in logs)


def test_wired_after_sidecars_and_before_the_server_in_both_paths():
    from pathlib import Path
    src = Path(routes.__file__).read_text(encoding="utf-8")
    assert src.count("await _schema_step(") == 2
    single = src.index("await _schema_step(run_id, stack_info.run_command")
    assert src.rindex("_start_sidecars_if_needed(", 0, single) < single < src.index("process_runner.start(", single)
