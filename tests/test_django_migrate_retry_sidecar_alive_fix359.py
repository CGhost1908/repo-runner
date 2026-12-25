"""Fix #359: Runner'in kurdugu PostgreSQL yan servisi VARKEN Django migrate yeniden denemesi sunucuyu/yan servisi durdurmaz.

openstax/openstax-cms (kayit 1531): `process_runner.stop` pod'u siliyordu, `migrate` var olmayan veritabanina
(`port 5432 failed: Connection refused`) baglaniyordu. Testler ag/Docker kullanmaz; AKISI sinar (imzayi degil)."""
import asyncio
import subprocess
from types import SimpleNamespace

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import django_migrate_retry as dmr
from backend.services.process_runner import ProcessRunner

RUN = "python manage.py runserver 0.0.0.0:8308"
PG_SIG = ["[SIDECAR] db (postgres:16-alpine) started",
          "You have 824 unapplied migration(s). Your project may not work properly until you apply the migrations",
          'django.db.utils.ProgrammingError: relation "wagtailcore_site" does not exist']
LIVE_ENV = {"DATABASE_PORT": "52060", "DATABASE_HOST": "127.0.0.1"}


def _fixture(monkeypatch, tmp_path, *, sidecar, returncode=0, healthy=True, run_key="r359"):
    calls = {"run": [], "pipeline": 0, "stopped": 0, "health": 0, "app_error_during": [], "status_during": [],
             "recorded": []}
    run = {"logs": list(PG_SIG), "app_error": "http_500", "status": "running"}
    routes.active_runs[run_key] = run

    def fake_run(cmd, **kw):
        calls["run"].append((cmd, kw["env"], kw["cwd"]))
        calls["app_error_during"].append(run.get("app_error"))
        calls["status_during"].append(run.get("status"))
        return SimpleNamespace(returncode=returncode, stdout="Applying sites.0001... OK\n", stderr="")

    async def fake_pipeline(run_id, req):
        calls["pipeline"] += 1

    async def fake_health(port, rid, timeout, log):
        calls["health"] += 1
        if not healthy:
            run["app_error"] = "http_500"
        return healthy, port

    monkeypatch.setattr(routes.subprocess, "run", fake_run)
    monkeypatch.setattr(routes.step_stream, "run", lambda cmd, **kw: fake_run(cmd, **kw).returncode)  # Fix #769
    monkeypatch.setattr(routes, "_execute_pipeline", fake_pipeline)
    monkeypatch.setattr(routes, "_health_with_port_discovery", fake_health)
    monkeypatch.setattr(routes.process_runner, "stop", lambda rid: calls.__setitem__("stopped", calls["stopped"] + 1))
    monkeypatch.setattr(routes.process_runner, "has_sidecar", lambda rid: sidecar)
    monkeypatch.setattr(routes.process_runner, "process_env", lambda rid: dict(LIVE_ENV) if sidecar else None)
    monkeypatch.setattr(routes.command_risk, "gate", lambda cmds, approved: None)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result",
                        lambda **kw: calls["recorded"].append(kw["status"]))
    req = RunRequest(repo_url="https://example.invalid/x.git", port=8308)
    stack = SimpleNamespace(run_command=RUN, entrypoint="manage.py", framework="django", install_command=None,
                            is_standard=True, services=[])
    logs = []
    ok = asyncio.run(routes._try_django_migrate_retry(run_key, req, tmp_path, tmp_path, stack, logs.append))
    return ok, calls, logs, run


def test_sidecar_alive_does_not_stop_server_or_restart_pipeline(monkeypatch, tmp_path):
    ok, calls, logs, run = _fixture(monkeypatch, tmp_path, sidecar=True)
    assert ok
    assert calls["stopped"] == 0, "yan servisi silen process_runner.stop cagrilmamali"
    assert calls["pipeline"] == 0, "yeniden deneme yeni (bos) pod kuran _execute_pipeline'i cagirmamali"
    assert calls["health"] == 1
    assert len(calls["run"]) == 1 and calls["run"][0][0][1:] == ["manage.py", "migrate", "--noinput"]
    assert any("AYAKTA" in l for l in logs)


def test_migrate_uses_server_env_with_moved_sidecar_port(monkeypatch, tmp_path):
    _, calls, _, _ = _fixture(monkeypatch, tmp_path, sidecar=True)
    env = calls["run"][0][1]
    assert env["DATABASE_PORT"] == "52060" and env["DATABASE_HOST"] == "127.0.0.1"
    assert calls["run"][0][2] == str(tmp_path)


def test_app_error_cleared_while_migrating_so_trial_loop_does_not_stop_run(monkeypatch, tmp_path):
    _, calls, _, run = _fixture(monkeypatch, tmp_path, sidecar=True)
    assert calls["app_error_during"] == [None]
    assert calls["status_during"] == [StatusEnum.INSTALLING]
    assert "app_error" not in run and run["is_healthy"] is True
    assert run["status"] == StatusEnum.RUNNING and calls["recorded"] == ["SUCCESS"]


def test_still_failing_after_migrate_keeps_app_error_and_does_not_record_success(monkeypatch, tmp_path):
    ok, calls, _, run = _fixture(monkeypatch, tmp_path, sidecar=True, healthy=False)
    assert ok and run["app_error"] == "http_500" and calls["recorded"] == [] and calls["stopped"] == 0


def test_failed_migrate_restores_error_and_leaves_sidecar_alone(monkeypatch, tmp_path):
    ok, calls, logs, run = _fixture(monkeypatch, tmp_path, sidecar=True, returncode=1)
    assert ok is False and calls["stopped"] == 0 and calls["pipeline"] == 0 and calls["health"] == 0
    assert run["app_error"] == "http_500" and run["status"] == StatusEnum.RUNNING
    assert any("migrate başarısız" in l for l in logs)


def test_migrate_oserror_restores_error(monkeypatch, tmp_path):
    def boom(cmd, **kw):
        raise OSError("yok")
    ok, calls, logs, run = _fixture(monkeypatch, tmp_path, sidecar=True)
    monkeypatch.setattr(routes.step_stream, "run", boom)
    run["app_error"] = None
    run.pop("django_migrate_retry", None)
    stack = SimpleNamespace(run_command=RUN, entrypoint="manage.py", framework="django", install_command=None,
                            is_standard=True, services=[])
    req = RunRequest(repo_url="https://example.invalid/x.git", port=8308)
    assert asyncio.run(routes._try_django_migrate_retry("r359", req, tmp_path, tmp_path, stack, logs.append)) is False
    assert run["app_error"] == "http_500"


def test_no_sidecar_keeps_old_stop_migrate_restart_path(monkeypatch, tmp_path):
    """SQLite / dis veritabani: davranis #290 ile birebir (stop, migrate, _execute_pipeline)."""
    sqlite_sig = ["You have 39 unapplied migration(s). x", "django.db.utils.OperationalError: no such table: django_site"]
    routes.active_runs["r359s"] = {"logs": sqlite_sig, "app_error": "http_500", "status": "running"}
    ok, calls, _, run = _fixture(monkeypatch, tmp_path, sidecar=False, run_key="r359s")
    assert ok and calls["stopped"] == 1 and calls["pipeline"] == 1 and calls["health"] == 0
    assert "app_error" not in run


def test_process_runner_remembers_env_and_sidecar_until_stop(monkeypatch):
    pr = ProcessRunner()
    assert pr.has_sidecar("k") is False and pr.process_env("k") is None
    pr.track_containers("k", ["rr_pod_x"])
    pr._envs["k"] = {"A": "1"}
    assert pr.has_sidecar("k") is True
    env = pr.process_env("k")
    env["A"] = "changed"
    assert pr.process_env("k") == {"A": "1"}, "kopya donmeli"
