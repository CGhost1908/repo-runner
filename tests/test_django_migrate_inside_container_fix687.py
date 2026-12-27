"""Fix #687: kapsayicidaki Django'nun gocu, kurulmus kapsayicinin ICINDE kosar; kapsayici bastan kurulmaz (Docker yok).

pretalx/pretalx c0d6ac7: ilk kapsayici 1924 sn'de hazirdi, semasi yoktu; #609 onu silip `pip install .`i bastan kosturdu, ikinci
kosu goce hic varamadan 2700 sn sinirinda bitti (toplam 4826 sn)."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest
from backend.services import django_migrate_retry as dmr
from tests.test_django_container_migrate_fix609 import CMD, LOG, PG

SQLITE = {"engine": "django.db.backends.sqlite3", "host": "", "port": "", "redirected": False}
POSTGRES = {"engine": "django.db.backends.postgresql", "host": "db", "port": "5432", "redirected": False}


def _run(tmp_path, monkeypatch, target, *, log=LOG, cmd=CMD, code=0, sidecar=False, name="rr_pretalx_8301", raises=None):
    calls, pipelines, stopped, logs = [], [], [], []

    def run(argv, **kw):
        calls.append(argv)
        if raises:
            raise raises
        if "shell -c" in argv[-1]:
            return SimpleNamespace(returncode=0, stdout=f"x\n{dmr.TARGET_MARK}{json.dumps(target)}\n" if target else "hata", stderr="")
        return SimpleNamespace(returncode=code, stdout="  Applying event.0001_initial... OK\n", stderr="")

    async def pipeline(run_id, req):
        pipelines.append(req.services[0].run_command)

    async def healthy(port, run_id, timeout, log_cb):
        return code == 0, port

    monkeypatch.setitem(routes.active_runs, "r687", {"logs": list(log), "app_error": "http_500", "status": "running"})
    monkeypatch.setattr(routes.subprocess, "run", run)
    monkeypatch.setattr(routes.step_stream, "run", lambda cmd, **kw: run(cmd, **kw).returncode)  # Fix #769
    monkeypatch.setattr(routes, "_execute_pipeline", pipeline)
    monkeypatch.setattr(routes, "_health_with_port_discovery", healthy)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", lambda **k: None)
    monkeypatch.setattr(routes.sidecars, "infra_for", lambda *a: [{"name": "db", "aliases": []}])
    monkeypatch.setattr(routes, "process_runner", SimpleNamespace(
        stop=lambda rid: stopped.append(rid), container_name=lambda rid: name, has_sidecar=lambda rid: sidecar))
    stack = SimpleNamespace(run_command=cmd, install_command=None, entrypoint="src/manage.py", framework="django", is_standard=True)
    ok = asyncio.run(routes._try_django_migrate_retry("r687", RunRequest(port=8301), tmp_path, tmp_path, stack, logs.append))
    return SimpleNamespace(ok=ok, calls=calls, pipelines=pipelines, stopped=stopped, logs=logs, run=routes.active_runs["r687"])


def test_migrates_in_the_running_container(tmp_path, monkeypatch):
    r = _run(tmp_path, monkeypatch, SQLITE)
    assert r.ok and r.run["is_healthy"] and not r.pipelines and not r.stopped
    assert r.calls[-1] == ["docker", "exec", "rr_pretalx_8301", "sh", "-c", "python src/manage.py migrate --noinput"]
    assert len(r.calls) == 2                                                         # bir sorgu, bir goc


def test_our_sidecar_database_is_accepted_by_its_service_name(tmp_path, monkeypatch):
    r = _run(tmp_path, monkeypatch, POSTGRES, log=PG, sidecar=True)
    assert r.ok and r.calls[-1][-1].endswith("migrate --noinput")


@pytest.mark.parametrize("target,sidecar", [
    ({**POSTGRES, "host": "db.example.com"}, True),
    ({**POSTGRES, "host": "host.docker.internal"}, True),
    ({**POSTGRES, "port": "6543"}, True),
    ({**POSTGRES, "redirected": True}, True),
    (POSTGRES, False),
])
def test_a_database_that_is_not_ours_is_never_migrated(tmp_path, monkeypatch, target, sidecar):
    r = _run(tmp_path, monkeypatch, target, log=PG, sidecar=sidecar)
    assert not r.ok and not r.pipelines and not any("migrate" in c[-1] for c in r.calls)
    assert r.run["app_error"] == "http_500"


def test_failed_migrate_does_not_rebuild(tmp_path, monkeypatch):
    r = _run(tmp_path, monkeypatch, SQLITE, code=1)
    assert not r.ok and not r.pipelines and r.run["app_error"] == "http_500"


@pytest.mark.parametrize("kw", [{"target": None}, {"target": SQLITE, "name": None}, {"target": SQLITE, "raises": OSError("docker yok")}])
def test_old_restart_when_the_container_cannot_be_asked(tmp_path, monkeypatch, kw):
    r = _run(tmp_path, monkeypatch, **kw)
    assert r.ok and r.stopped and "migrate --noinput && python src/manage.py runserver" in r.pipelines[0]


@pytest.mark.parametrize("script,expected", [
    ("cd backend && pip install . && python manage.py runserver 0:1", "cd backend && python manage.py"),
    ("pip install . && A=1 python manage.py runserver 0:1", "A=1 python manage.py"),
    ("(cd web && npm i); python manage.py runserver 0:1", None),                      # calisma klasoru belirsiz
    ("cd a && cd b && python manage.py runserver 0:1", None),
])
def test_manage_command_keeps_folder_and_environment(script, expected):
    assert dmr.boxed_manage(f'docker run -p 1:1 img sh -c "{script}"') == expected
