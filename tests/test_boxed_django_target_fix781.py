"""Fix #781: kapsayici ici goc (#687), deponun `shell` komutu ezilmisse de calisir ve sorgu surerken kosu kesilmez.

pretalx/pretalx c4f9936: `shell -c` "Call this command with an --event or disable scoping with --unsafe-disable-scopes!" yazip
-1 ile cikiyor; hedef okunamayinca #609 kapsayiciyi bastan kurdu, bu sirada dongu `app_error` isaretini gorup /stop cagirdi.
"""
import asyncio
import json
import shlex
import subprocess
import sys
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import django_migrate_retry as dmr

LOG = ["django.db.utils.OperationalError: no such table: event_event", '[25/Dec/2026 10:23:52] "GET / HTTP/1.1" 500 177756',
       "[ERROR] Sunucu :8301 portunda ayakta ama isteklere HTTP 500 dönüyor"]
CMD = 'docker run --rm -p {port}:{port} -v {repo}:/app -w /app python:3 sh -c "pip install . && python src/manage.py runserver 0.0.0.0:8301"'
SHELL_ERROR = "Call this command with an --event or disable scoping with --unsafe-disable-scopes!\n"
SQLITE = {"engine": "django.db.backends.sqlite3", "host": "", "port": "", "redirected": False}
REMOTE = {"engine": "django.db.backends.postgresql", "host": "db.example.com", "port": "5432", "redirected": False}


def _run(tmp_path, monkeypatch, target, on_probe=lambda run: None):
    calls, pipelines, logs = [], [], []
    run_state = {"logs": list(LOG), "app_error": "http_500", "status": StatusEnum.RUNNING}

    def run(argv, **kw):
        calls.append(argv)
        if "migrate" in argv[-1].split():
            return 0
        assert "app_error" not in run_state, "izleyen taraf bu isareti gorunce kosuyu durduruyor"
        on_probe(run_state)
        if " shell -c " in argv[-1]:
            return SimpleNamespace(returncode=255, stdout=SHELL_ERROR, stderr="")
        return SimpleNamespace(returncode=0, stdout=f"{dmr.TARGET_MARK}{json.dumps(target)}\n" if target else "", stderr="")

    async def pipeline(run_id, req):
        pipelines.append(req.services[0].run_command)

    async def healthy(port, run_id, timeout, log_cb):
        return True, port

    monkeypatch.setitem(routes.active_runs, "r781", run_state)
    monkeypatch.setattr(routes.subprocess, "run", run)
    monkeypatch.setattr(routes.step_stream, "run", run)
    monkeypatch.setattr(routes, "_execute_pipeline", pipeline)
    monkeypatch.setattr(routes, "_health_with_port_discovery", healthy)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", lambda **k: None)
    monkeypatch.setattr(routes, "process_runner", SimpleNamespace(
        stop=lambda rid: None, container_name=lambda rid: "rr_pretalx_8301", has_sidecar=lambda rid: False))
    stack = SimpleNamespace(run_command=CMD, install_command=None, entrypoint="src/manage.py", framework="django", is_standard=True)
    ok = asyncio.run(routes._try_django_migrate_retry("r781", RunRequest(port=8301), tmp_path, tmp_path, stack, logs.append))
    return SimpleNamespace(ok=ok, calls=calls, pipelines=pipelines, logs=logs, run=run_state)


def test_overridden_shell_command_does_not_force_a_reinstall(tmp_path, monkeypatch):
    r = _run(tmp_path, monkeypatch, SQLITE)
    assert r.ok and r.run["is_healthy"] is True and r.pipelines == []
    assert r.calls[-1] == ["docker", "exec", "rr_pretalx_8301", "sh", "-c", "python src/manage.py migrate --noinput"]


def test_second_probe_keeps_the_ownership_rule(tmp_path, monkeypatch):
    r = _run(tmp_path, monkeypatch, REMOTE)
    assert not r.ok and r.pipelines == [] and not any("migrate" in c[-1].split() for c in r.calls)
    assert r.run["app_error"] == "http_500"


def test_a_run_stopped_during_the_probe_is_not_started_again(tmp_path, monkeypatch):
    r = _run(tmp_path, monkeypatch, None, on_probe=lambda run: run.update(status=StatusEnum.STOPPED))
    assert not r.ok and r.pipelines == [] and r.run["status"] == StatusEnum.STOPPED


@pytest.mark.parametrize("script,manage", [
    ("pip install . && python -m pretalx runserver 0.0.0.0:8301", "python -m pretalx"),
    ("cd src && DEBUG=1 python -m pretalx runserver", "cd src && DEBUG=1 python -m pretalx"),
    ("python src/manage.py runserver", "python src/manage.py"),
    ("python -m http.server 8301", None),
])
def test_module_form_of_manage_py(script, manage):
    cmd = f'docker run --rm python:3 sh -c "{script}"'
    assert dmr.boxed_manage(cmd) == manage
    planned = dmr.container_plan({}, LOG, cmd)
    assert (planned is None) == (manage is None)
    if manage:
        assert "migrate --noinput && " in planned and dmr.container_plan({}, LOG, planned) is None
        assert dmr.settings_probe(manage).startswith(manage.rsplit("python", 1)[0] + "python -c ")


@pytest.mark.parametrize("form", ["python src/manage.py", "python -m proj"])
def test_probe_reads_the_target_without_running_any_command(tmp_path, form):
    main = ("import os, sys\nos.environ.setdefault('DJANGO_SETTINGS_MODULE', 'proj.settings')\n"
            "import proj\nif __name__ == '__main__':\n    from django.core.management import execute_from_command_line\n"
            "    execute_from_command_line(sys.argv)\n")
    files = {
        "django/__init__.py": "", "django/core/__init__.py": "",
        "django/core/management/__init__.py": "def execute_from_command_line(argv=None):\n    raise SystemExit('komut calisti')\n",
        "django/conf/__init__.py": "class settings:\n    DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'PASSWORD': 'gizli'}}\n",
        "src/manage.py": main, "src/proj/__init__.py": "", "proj/__init__.py": "", "proj/__main__.py": main,
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    argv = [sys.executable, *shlex.split(dmr.settings_probe(form))[1:]]
    done = subprocess.run(argv, cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert dmr.parse_target(done.stdout) == SQLITE, done.stderr
    assert "gizli" not in done.stdout
