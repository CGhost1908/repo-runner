"""Fix #357: Django repo that gitignores its migrations and declares `makemigrations` -> migrate steps before runserver."""
import asyncio
import subprocess
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.services import django_makemigrations as dm

RUN = "python manage.py runserver 0.0.0.0:8301"


def _app(root, name, migration_files=(), models=True):
    app = root / name
    (app / "migrations").mkdir(parents=True)
    (app / "migrations" / "__init__.py").write_text("", encoding="utf-8")
    if models:
        (app / "models.py").write_text("", encoding="utf-8")
    for f in migration_files:
        (app / "migrations" / f).write_text("", encoding="utf-8")
    return app


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n  backend:\n    command: sh -c 'uv run manage.py makemigrations && uv run manage.py migrate'\n", encoding="utf-8")
    back = tmp_path / "backend"
    back.mkdir()
    (back / "manage.py").write_text("", encoding="utf-8")
    _app(back, "authentication")                       # models, no migration file
    _app(back, "events", ["0001_initial.py"])
    return tmp_path


def test_plan_when_all_three_signals(repo):
    assert dm.plan(RUN, repo, repo / "backend") == [
        "python manage.py makemigrations --noinput", "python manage.py migrate --noinput"]


def test_no_declaration_means_unchanged(repo):
    (repo / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    assert dm.plan(RUN, repo, repo / "backend") is None


def test_all_apps_already_migrated_means_unchanged(repo):
    (repo / "backend" / "authentication" / "migrations" / "0001_initial.py").write_text("", encoding="utf-8")
    assert dm.plan(RUN, repo, repo / "backend") is None


def test_app_without_models_is_ignored(repo):
    _app(repo / "backend", "helpers", models=False)
    assert dm.apps_missing_migrations(repo / "backend") == ["authentication"]


def test_other_run_command_means_unchanged(repo):
    assert dm.plan("uvicorn app:app", repo, repo / "backend") is None
    assert dm.plan(None, repo, repo / "backend") is None


def test_readme_declaration_is_enough(repo):
    (repo / "docker-compose.yml").unlink()
    (repo / "README.md").write_text("Run `python manage.py makemigrations` first.\n", encoding="utf-8")
    assert dm.plan("python manage.py runserver 0.0.0.0:1", repo, repo / "backend") is not None


def _run_step(repo, monkeypatch, before, after, rc=0):
    calls = []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw["env"].get("DATABASE_PORT")))
        return SimpleNamespace(returncode=rc, stdout="ok", stderr="")

    monkeypatch.setattr(routes.subprocess, "run", fake_run)
    logs = []
    asyncio.run(routes._django_makemigrations_step(RUN, before, after, repo / "backend", repo, "manage.py", {}, None, logs.append))
    return calls, logs


def test_step_runs_both_commands_with_sidecar_env(repo, monkeypatch):
    calls, _ = _run_step(repo, monkeypatch, ["py", "manage.py"], ["DATABASE_PORT=54321", "py", "manage.py"])
    assert [c[0][2] for c in calls] == ["makemigrations", "migrate"]
    assert {c[1] for c in calls} == {"54321"}


def test_step_skipped_without_sidecar(repo, monkeypatch):
    calls, _ = _run_step(repo, monkeypatch, ["py", "manage.py"], ["py", "manage.py"])
    assert calls == []


def test_failed_makemigrations_stops_chain_and_warns(repo, monkeypatch):
    calls, logs = _run_step(repo, monkeypatch, ["py"], ["A=1", "py"], rc=1)
    assert len(calls) == 1 and any("[WARNING] makemigrations başarısız" in l for l in logs)


def test_timeout_is_only_a_warning(repo, monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired("x", 1)
    monkeypatch.setattr(routes.subprocess, "run", boom)
    logs = []
    asyncio.run(routes._django_makemigrations_step(RUN, ["py"], ["A=1", "py"], repo / "backend", repo, None, {}, None, logs.append))
    assert any("[WARNING]" in l for l in logs)
