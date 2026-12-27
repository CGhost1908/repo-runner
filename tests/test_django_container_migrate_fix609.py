"""Fix #609: Django kapsayicida (Windows yeniden denemesi) semasiz SQLite ile HTTP 500 veriyor -> ayni komut `migrate` ile bir kez.

Satirlar pretalx/pretalx b830e67.log'dan (Python 3.15 kapsayicisi; stdout tamponlu, `unapplied migration` satiri yok).
"""
import asyncio
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest
from backend.services import django_migrate_retry as dmr
from tests.test_multi_service_rule_retry_fix600 import Runner, _run

CMD = ('docker run --rm --name rr_pretalx_8301 -p 8301:8301 -e PORT=8301 -v C:/ws/pretalx:/app -w /app python:3 sh -c '
       '"(apt-get update || echo \'UYARI: apt\'); pip install . && python src/manage.py runserver 0.0.0.0:8301"')
LOG = ["sqlite3.OperationalError: no such table: event_event",
       "django.db.utils.OperationalError: no such table: event_event",
       '[24/Dec/2026 11:08:09] "GET / HTTP/1.1" 500 177756']
PG = ['[SIDECAR] db (postgres:16) started', 'django.db.utils.ProgrammingError: relation "event_event" does not exist']


def test_migrate_goes_right_before_runserver_once():
    run = {}
    out = dmr.container_plan(run, LOG, CMD)
    assert out == CMD.replace("&& python src", "&& python src/manage.py migrate --noinput && python src")
    assert run[dmr.RETRY_KEY] and dmr.container_plan(run, LOG, out) is None
    assert dmr.container_plan({}, LOG, out) is None                       # komut zaten migrate yapiyor


def test_env_prefix_applies_to_both_commands():
    out = dmr.container_plan({}, LOG, 'docker run -p 1:1 img sh -c "A=1 python manage.py runserver 0:1"')
    assert out.endswith('"A=1 python manage.py migrate --noinput && A=1 python manage.py runserver 0:1"')


@pytest.mark.parametrize("lines,cmd", [
    ([], CMD),
    (LOG, "python src/manage.py runserver 0.0.0.0:8301"),                # yerel: #290'in isi
    (LOG, "docker run img python manage.py runserver 0:1"),              # kabuk yok, `&&` eklenemez
    (LOG, 'docker run img sh -c "gunicorn app"'),
    (PG[1:], CMD),                                                       # yan servis yok: gercek veritabani olabilir
])
def test_no_signal_changes_nothing(lines, cmd):
    run = {}
    assert dmr.container_plan(run, lines, cmd) is None and run == {}


def test_our_postgres_sidecar_counts():
    assert dmr.container_plan({}, PG, CMD)


def test_single_service_path_restarts_with_the_new_command(tmp_path, monkeypatch):
    seen, stopped = [], []

    async def pipeline(run_id, req):
        seen.append(req.services[0])

    monkeypatch.setitem(routes.active_runs, "r609", {"logs": list(LOG), "app_error": "http_500", "status": "running"})
    monkeypatch.setattr(routes, "_execute_pipeline", pipeline)
    monkeypatch.setattr(routes.process_runner, "stop", lambda rid: stopped.append(rid))
    stack = SimpleNamespace(run_command=CMD, entrypoint="src/manage.py", framework="django")
    ok = asyncio.run(routes._try_django_migrate_retry("r609", RunRequest(port=8301), tmp_path, tmp_path, stack, lambda m: None))
    assert ok and stopped == ["r609"] and "migrate --noinput" in seen[0].run_command and seen[0].install_command is None
    assert "app_error" not in routes.active_runs["r609"]


def test_multi_service_backend_in_a_container_is_retried_too(tmp_path, monkeypatch):
    class Boxed(Runner):
        def start(self, key, cmd, cwd, log_cb=None, extra_env=None):
            proc = super().start(key, cmd, cwd, log_cb, extra_env)
            if key == "r" and not any("migrate" in t for t in cmd):
                self.live[key] = False
                for ln in LOG:
                    log_cb(ln)
            elif key == "r":
                self.live[key], self.error_500 = True, False
            return proc

    monkeypatch.setattr("tests.test_multi_service_rule_retry_fix600.ServiceConfig",
                        lambda **k: routes.ServiceConfig(**{**k, **({"run_command": CMD, "install_command": None} if k["id"] == "backend" else {})}))
    runner = Boxed([], [], error_500=True)
    run, _ = _run(tmp_path, monkeypatch, runner)
    assert [k for k, _ in runner.started] == ["r", "r:frontend", "r"] and run["is_healthy"] is True
