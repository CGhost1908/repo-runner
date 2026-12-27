"""Fix #290: Django runserver + SQLite `no such table` + `unapplied migration(s)` -> migrate --noinput bir kez, sonra yeniden deneme."""
import asyncio
import subprocess
from pathlib import Path
from types import SimpleNamespace

from backend.api import routes
from backend.models import RunRequest
from backend.services import django_migrate_retry as dmr

RUN = "python manage.py runserver 0.0.0.0:8308"
SIG = ["You have 39 unapplied migration(s). Your project may not work properly until you apply the migrations",
       "django.db.utils.OperationalError: no such table: django_site"]


def test_signature_needs_both_lines_and_sqlite_style_error():
    assert dmr.signature(SIG)
    assert not dmr.signature(SIG[:1]) and not dmr.signature(SIG[1:])
    assert not dmr.signature([SIG[0], 'django.db.utils.OperationalError: connection to server at "db" failed'])  # postgres/mysql


def test_plan_builds_migrate_from_runserver_and_runs_once():
    run = {}
    assert dmr.plan(run, SIG, RUN) == "python manage.py migrate --noinput"
    assert dmr.plan(run, SIG, RUN) is None  # ust sinir 1
    assert dmr.plan({}, SIG, "uvicorn app:app") is None and dmr.plan({}, SIG, None) is None
    assert dmr.plan({}, [], RUN) is None
    assert dmr.migrate_command("python src/manage.py runserver 0.0.0.0:1") == "python src/manage.py migrate --noinput"


def _fixture(monkeypatch, tmp_path, returncode):
    calls = {"run": [], "pipeline": 0, "stopped": 0}
    routes.active_runs["r290"] = {"logs": list(SIG), "app_error": "http_500", "status": "running"}

    def fake_run(cmd, **kw):
        calls["run"].append((cmd, kw["cwd"], kw["timeout"]))
        return SimpleNamespace(returncode=returncode, stdout="Applying sites.0001... OK\n", stderr="")

    async def fake_pipeline(run_id, req):
        calls["pipeline"] += 1
        assert req.services[0].run_command == RUN and req.services[0].install_command is None

    monkeypatch.setattr(routes.subprocess, "run", fake_run)
    monkeypatch.setattr(routes.step_stream, "run", lambda cmd, **kw: fake_run(cmd, **kw).returncode)  # Fix #769
    monkeypatch.setattr(routes, "_execute_pipeline", fake_pipeline)
    monkeypatch.setattr(routes.process_runner, "stop", lambda rid: calls.__setitem__("stopped", calls["stopped"] + 1))
    monkeypatch.setattr(routes.command_risk, "gate", lambda cmds, approved: None)
    req = RunRequest(repo_url="https://example.invalid/x.git", port=8308)
    stack = SimpleNamespace(run_command=RUN, entrypoint="manage.py", framework="django")
    logs = []
    ok = asyncio.run(routes._try_django_migrate_retry("r290", req, tmp_path, tmp_path, stack, logs.append))
    return ok, calls, logs


def test_retry_runs_migrate_then_restarts(monkeypatch, tmp_path):
    ok, calls, _ = _fixture(monkeypatch, tmp_path, 0)
    assert ok and calls["pipeline"] == 1 and calls["stopped"] == 1
    cmd, cwd, timeout = calls["run"][0]
    assert cmd[1:] == ["manage.py", "migrate", "--noinput"] and cwd == str(tmp_path) and timeout == 300
    assert "app_error" not in routes.active_runs["r290"]


def test_failed_migrate_does_not_restart(monkeypatch, tmp_path):
    ok, calls, logs = _fixture(monkeypatch, tmp_path, 1)
    assert not ok and calls["pipeline"] == 0 and any("migrate başarısız" in l for l in logs)


def test_wired_after_exit_branch_before_late_health():
    src = Path(routes.__file__).read_text(encoding="utf-8")
    assert src.index("_try_django_migrate_retry(run_id") < src.index("late_health.start(")
    assert 'app_error") == "http_500" and proc.poll() is None' in src
