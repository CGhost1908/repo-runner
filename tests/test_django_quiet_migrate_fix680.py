"""Fix #680: 500 vermeyen ama gocleri uygulanmamis Django, yalniz bu kosunun yan servis veritabaninda goc alir (ag/Docker yok).

Gunluk satirlari TruePPM/trueppm d97ca43: kok 404, `You have 195 unapplied migration(s)`, on yuz acik."""
import json
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest, ServiceConfig, StatusEnum
from backend.services import django_migrate_retry as dmr
from backend.services import service_retry, sidecars

LINES = ["You have 195 unapplied migration(s). Your project may not work properly until you apply the migrations for app(s): access",
         "Run 'python manage.py migrate' to apply them.", "Starting development server at http://127.0.0.1:8301/",
         '[25/Dec/2026 07:36:12] "GET / HTTP/1.1" 404 7173']
OWN = {"engine": "django.db.backends.postgresql", "host": "127.0.0.1", "port": "56615", "redirected": False}
RUN = "python manage.py runserver 0.0.0.0:8301"


class Runner:
    def __init__(self, root, sidecar=True):
        self._containers = {"r": [sidecars.pod_name(root)]} if sidecar else {}
        self._pod_owner, self.started, self.stopped = {}, [], []

    def start(self, key, cmd, cwd, log_cb=None, extra_env=None):
        self.started.append(key)
        for line in LINES if "manage.py" in " ".join(cmd) else []:
            log_cb(line)
        return SimpleNamespace(poll=lambda: None, returncode=None)

    def stop(self, key, children=True):
        self.stopped.append(key)

    def has_sidecar(self, key):
        return bool(self._containers.get(key))

    def track_containers(self, *a):
        pass

    def release_previous(self, key):
        return False

    def free_port(self, port, log=None):
        return []

    def discover_listening_ports(self, key):
        return []

    def server_error(self, key):
        return None

    def process_env(self, key):
        return {"DATABASE_URL": "postgres://u:p@127.0.0.1:56615/x"}

    async def check_health(self, port, timeout_seconds=5.0, run_id=None):
        return True


def _run(tmp_path, monkeypatch, *, multi, target=OWN, sidecar=True, code=0, stop=False):
    import asyncio
    (tmp_path / "backend").mkdir()
    (tmp_path / "frontend").mkdir()
    runner, calls = Runner(tmp_path, sidecar), []
    runs = {"r": {"status": StatusEnum.CLONING, "logs": []}}

    def run(cmd, **kw):
        if "shell" in cmd:
            return SimpleNamespace(returncode=0, stdout=f"9 objects imported\n{dmr.TARGET_MARK}{json.dumps(target)}\n", stderr="")
        calls.append((cmd[1:], kw["env"]["DATABASE_URL"], len([m for m in runs["r"]["logs"] if "[SUCCESS]" in m])))
        if stop:
            runs["r"]["status"] = StatusEnum.STOPPED
        return SimpleNamespace(returncode=code, stdout="Applying access.0001_initial... OK\n", stderr="")

    monkeypatch.setattr(routes, "process_runner", runner)
    monkeypatch.setattr(routes.subprocess, "run", run)
    monkeypatch.setattr(routes.step_stream, "run", lambda cmd, **kw: run(cmd, **kw).returncode)  # Fix #769
    monkeypatch.setattr(sidecars, "pod_host_ports", lambda pod: {5432: 56615})
    monkeypatch.setattr(sidecars, "infra_services", lambda d: [])
    monkeypatch.setattr(routes.repo_manager, "prepare_repo", lambda req, rid: tmp_path)
    monkeypatch.setattr(routes.detector, "analyze", lambda d, port=0: SimpleNamespace(
        framework="django", is_standard=True, ai_requirements=None, install_command=None, run_command=RUN,
        entrypoint=None, services=[], detected_files=[]))
    monkeypatch.setattr(routes.env_manager, "create_venv", lambda *a, **k: None)
    monkeypatch.setattr(routes.env_manager, "install_dependencies", lambda *a: True)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", lambda **k: None)
    monkeypatch.setattr(routes, "active_runs", runs)
    monkeypatch.setattr(routes, "broadcast_log", lambda rid, m: runs[rid]["logs"].append(m))
    svcs = [ServiceConfig(id="backend", role="backend", name="API", framework="django", working_dir="backend",
                          install_command=None, run_command=RUN, port=8301),
            ServiceConfig(id="frontend", role="frontend", name="Web", framework="vite", working_dir="frontend",
                          install_command=None, run_command="npm run dev", port=5173)]
    asyncio.run(routes._execute_pipeline("r", RunRequest(services=svcs if multi else svcs[:1], port=8301)))
    return runs["r"], calls, runner


both = pytest.mark.parametrize("multi", [False, True])


@both
def test_healthy_server_gets_its_schema_once_without_a_restart(tmp_path, monkeypatch, multi):
    run, calls, runner = _run(tmp_path, monkeypatch, multi=multi)
    # basari satirindan ONCE, sunucunun kendi ortamiyla
    assert calls == [(["manage.py", "migrate", "--noinput"], "postgres://u:p@127.0.0.1:56615/x", 0)]
    assert runner.started == ["r", "r:frontend"][:1 + multi] and "r" not in runner.stopped
    assert run["is_healthy"] is True


@both
def test_failed_migrate_only_warns(tmp_path, monkeypatch, multi):
    run, calls, runner = _run(tmp_path, monkeypatch, multi=multi, code=1)
    assert len(calls) == 1 and run["is_healthy"] is True and "app_error" not in run and "r" not in runner.stopped
    assert any("[WARNING] migrate" in m for m in run["logs"])


@both
@pytest.mark.parametrize("target,sidecar", [
    ({**OWN, "host": "db.example.com"}, True),            # uzak
    ({**OWN, "port": "5432"}, True),                      # kullanicinin yerel PostgreSQL'i: pod 56615'te
    ({**OWN, "port": ""}, True),
    ({**OWN, "host": ""}, True),
    ({**OWN, "redirected": True}, True),                  # OPTIONS host/service adresi degistirir
    ({**OWN, "engine": "django.db.backends.sqlite3", "host": "", "port": ""}, True),
    (OWN, False),                                         # yan servisi bu kosu baslatmadi
])
def test_a_database_that_is_not_ours_is_never_migrated(tmp_path, monkeypatch, multi, target, sidecar):
    run, calls, _ = _run(tmp_path, monkeypatch, multi=multi, target=target, sidecar=sidecar)
    assert calls == [] and run["is_healthy"] is True


@both
def test_run_stopped_during_migrate_is_not_reported_as_success(tmp_path, monkeypatch, multi):
    run, _, _ = _run(tmp_path, monkeypatch, multi=multi, stop=True)
    assert run["status"] == StatusEnum.STOPPED and not run.get("is_healthy")


def test_quiet_plan_runs_once_and_needs_the_line():
    state = {}
    assert dmr.quiet_plan(state, ["Not Found: /"], RUN) is None and not state
    assert dmr.quiet_plan(state, LINES, "docker run x") is None
    assert dmr.quiet_plan(state, LINES, RUN) == "python manage.py migrate --noinput"
    assert dmr.quiet_plan(state, LINES, RUN) is None


def test_probe_reads_the_default_database_of_the_real_settings_shape():
    import io
    from contextlib import redirect_stdout
    import sys
    from types import ModuleType
    conf = ModuleType("django.conf")
    conf.settings = SimpleNamespace(DATABASES={"default": {"ENGINE": OWN["engine"], "HOST": "127.0.0.1", "PORT": 56615,
                                                           "PASSWORD": "gizli", "OPTIONS": {"service": "x"}}})
    old = {k: sys.modules.get(k) for k in ("django", "django.conf")}
    sys.modules.update({"django": ModuleType("django"), "django.conf": conf})
    out = io.StringIO()
    try:
        with redirect_stdout(out):
            exec(dmr.TARGET_PROBE, {})
    finally:
        for k, v in old.items():
            sys.modules.pop(k) if v is None else sys.modules.__setitem__(k, v)
    assert dmr.parse_target(out.getvalue()) == {**OWN, "redirected": True} and "gizli" not in out.getvalue()
