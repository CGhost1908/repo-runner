"""Fix #480: SQLite migrate yeniden denemesi sururken `app_error` isareti dururdu; izleyen taraf kosuyu /stop ile kesiyordu."""
import asyncio
from types import SimpleNamespace

from backend.api import routes
from backend.models import RunRequest

RUN = "python manage.py runserver 0.0.0.0:8308"
# trial-logs/juntagrico__juntagrico__4dde2e7.log satirlari
LOG = ["You have 39 unapplied migration(s). Your project may not work properly until you apply the migrations for app(s): "
       "admin, auth, contenttypes, impersonate, juntagrico, sessions, sites.",
       "django.db.utils.OperationalError: no such table: django_site"]


def _retry(monkeypatch, tmp_path, returncode):
    seen = {}
    routes.active_runs["r480"] = {"logs": list(LOG), "app_error": "http_500", "status": "running"}

    def fake_migrate(cmd, **kw):
        run = routes.active_runs["r480"]
        seen.update(app_error=run.get("app_error"), status=run["status"])  # izleyicinin migrate sirasinda gordugu durum
        return SimpleNamespace(returncode=returncode, stdout="", stderr="")

    async def fake_pipeline(run_id, req):
        seen["pipeline"] = True

    monkeypatch.setattr(routes.subprocess, "run", fake_migrate)
    monkeypatch.setattr(routes.step_stream, "run", lambda cmd, **kw: fake_migrate(cmd, **kw).returncode)  # Fix #769
    monkeypatch.setattr(routes, "_execute_pipeline", fake_pipeline)
    monkeypatch.setattr(routes.process_runner, "stop", lambda rid: None)
    req = RunRequest(repo_url="https://example.invalid/x.git", port=8308)
    stack = SimpleNamespace(run_command=RUN, entrypoint="manage.py", framework="django")
    ok = asyncio.run(routes._try_django_migrate_retry("r480", req, tmp_path, tmp_path, stack, lambda _m: None))
    return ok, seen, routes.active_runs["r480"]


def test_watcher_never_sees_app_error_while_migrate_runs(monkeypatch, tmp_path):
    ok, seen, _ = _retry(monkeypatch, tmp_path, 0)
    assert ok and seen["pipeline"]
    assert seen["app_error"] is None
    assert str(getattr(seen["status"], "value", seen["status"])) == "installing"


def test_failed_migrate_restores_the_error(monkeypatch, tmp_path):
    ok, _, run = _retry(monkeypatch, tmp_path, 1)
    assert not ok and run["app_error"] == "http_500"
    assert str(getattr(run["status"], "value", run["status"])) == "failed"
