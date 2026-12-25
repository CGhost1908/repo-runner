"""Fix #600: cok servisli kosuda dusen servis tek servisli kosunun kurallarindan yararlanir, otekiler durmaz.

Gunluk satirlari gercek kosulardan: exa-studio/ApiVault 47a9ef5 (DB_ENGINE), Monamoxie/metton-app 63cc551 (runserver yasiyor),
juntagrico (Django semasi yok). Surec/Docker/ag yok.
"""
import asyncio
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest, ServiceConfig, StatusEnum
from backend.services import ci_services_sidecar, missing_env_retry, named_env_retry, service_retry

DB_ENGINE = ["    'ENGINE': env('DB_ENGINE'),", "    raise ImproperlyConfigured(error_msg) from exc",
             "django.core.exceptions.ImproperlyConfigured: Set the DB_ENGINE environment variable"]
NAMED = ["ValueError: APP_SECRET_KEY must be exactly 32 characters long"]
NO_TABLE = ["You have 18 unapplied migration(s). Your project may not work properly until you apply the migrations",
            "django.db.utils.OperationalError: no such table: auth_user"]
ENV_DEV = "DB_ENGINE=django.db.backends.sqlite3\nDB_NAME=apivault\n"


class Runner:
    """`needs` adlarinin tumu ortamda olmadan arka uc `crash[i]` satirlariyla duser (alive=True: surec yasar, port acilmaz)."""

    exit_code = 1

    def __init__(self, needs, crash, alive=False, frontend_noise=(), error_500=False):
        self.needs, self.crash, self.alive, self.noise, self.error_500 = needs, crash, alive, frontend_noise, error_500
        self.live, self.started, self.stopped, self.envs = {}, [], [], {}

    def start(self, key, cmd, cwd, log_cb=None, extra_env=None):
        assert key not in self.live, "gercek start() cocuklari da durdurur; once stop(children=False) gerekir"
        env = dict(extra_env or {})
        if "manage.py" in " ".join(cmd):
            missing = [i for i, n in enumerate(self.needs) if n not in env]
            ok = not missing and not self.error_500
            for ln in self.crash[missing[0]] if missing else NO_TABLE if self.error_500 else []:
                log_cb(ln)
        else:
            ok, missing = True, []
            for ln in self.noise:
                log_cb(ln)
        self.started.append((key, list(cmd)))
        self.live[key], self.envs[key] = ok, env
        code = self.exit_code if missing and not self.alive else None
        return SimpleNamespace(poll=lambda: code, returncode=code)

    def stop(self, key, children=True):
        gone = [k for k in self.live if k == key or (children and k.startswith(key + ":"))]
        for k in gone:
            self.live.pop(k)
        self.stopped += gone
        return bool(gone)

    def release_previous(self, key):
        return False

    def free_port(self, port, log=None):
        return []

    def discover_listening_ports(self, key):
        return []

    def server_error(self, key):
        return 500 if self.error_500 and key == "r" else None

    def process_env(self, key):
        return {**self.envs[key], "DB_HOST": "127.0.0.1"}

    async def check_health(self, port, timeout_seconds=5.0, run_id=None):
        return self.live.get(run_id, False)


def _run(tmp_path, monkeypatch, runner):
    (tmp_path / "backend").mkdir(exist_ok=True)
    (tmp_path / "frontend").mkdir()
    installs = []
    monkeypatch.setattr(routes, "process_runner", runner)
    monkeypatch.setattr(routes.repo_manager, "prepare_repo", lambda req, rid: tmp_path)
    monkeypatch.setattr(routes.detector, "analyze", lambda d, port=0: SimpleNamespace(
        framework="django", is_standard=True, ai_requirements=None, install_command=None, run_command=None,
        entrypoint=None, services=[], detected_files=[]))
    monkeypatch.setattr(routes.sidecars, "infra_services", lambda d: [])
    monkeypatch.setattr(routes.env_manager, "create_venv", lambda *a, **k: None)
    monkeypatch.setattr(routes.env_manager, "install_dependencies", lambda d, cmd, *a: installs.append(cmd) or True)
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda *a: True)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", lambda **k: None)
    svcs = [ServiceConfig(id="backend", role="backend", name="API", framework="django", working_dir="backend",
                          install_command="pip install .", run_command="python manage.py runserver 0.0.0.0:8301", port=8301),
            ServiceConfig(id="frontend", role="frontend", name="Web", framework="vite", working_dir="frontend",
                          install_command="npm install", run_command="npm run dev", port=5173)]
    runs = {"r": {"status": StatusEnum.CLONING, "logs": []}}
    monkeypatch.setattr(routes, "active_runs", runs)
    monkeypatch.setattr(routes, "broadcast_log", lambda rid, m: runs[rid]["logs"].append(m))
    asyncio.run(routes._execute_pipeline("r", RunRequest(services=svcs, port=8301)))
    assert list(runs) == ["r"] and not service_retry._captured  # gecici kapsam kalmaz
    return runs["r"], installs


@pytest.mark.parametrize("alive", [False, True])
def test_two_rules_in_a_row_recover_only_the_backend(tmp_path, monkeypatch, alive):
    needs, crash = ["APP_SECRET_KEY"], [NAMED]
    if not alive:  # #441 yalniz cikan surece uygulanir
        needs, crash = ["DB_ENGINE", "APP_SECRET_KEY"], [DB_ENGINE, NAMED]
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / ".env.dev").write_text(ENV_DEV, encoding="utf-8")
    (tmp_path / ".env.sample").write_text("APP_SECRET_KEY=abcdefghijklmnopqrstuvwxyz123456\n", encoding="utf-8")
    runner = Runner(needs, crash, alive=alive)
    run, installs = _run(tmp_path, monkeypatch, runner)
    assert [k for k, _ in runner.started] == ["r", "r:frontend"] + ["r"] * len(needs)
    assert runner.stopped == ["r"] * len(needs)                                  # on yuz hic durmadi
    assert run["is_healthy"] is True and run["status"] == StatusEnum.RUNNING
    assert installs == ["pip install .", "npm install"]                          # kurulum yinelenmez
    assert run["services"][0]["install_command"] == "pip install ."
    assert missing_env_retry.ENV_KEY not in run and named_env_retry.RETRY_KEY not in run   # sinirlar servise ait
    assert "APP_SECRET_KEY" in run[named_env_retry.ENV_KEY]                      # Fix #621: deger durum kaydinda okunur
    assert "abcdefghijklmnopqrstuvwxyz123456" not in "\n".join(run["logs"])


def test_rule_that_does_not_help_ends_in_failure(tmp_path, monkeypatch):
    runner = Runner(["DB_ENGINE"], [DB_ENGINE])
    run, _ = _run(tmp_path, monkeypatch, runner)                                 # depoda deger yok
    assert len(runner.started) == 2 and runner.stopped == []
    assert run["is_healthy"] is False and run["status"] == StatusEnum.FAILED


@pytest.mark.parametrize("tail,recovered", [([], True), (["bitti"] * 60, False)])
def test_exit_code_zero_counts_only_with_an_exception(tmp_path, monkeypatch, tail, recovered):  # Fix #592
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / ".env.dev").write_text(ENV_DEV, encoding="utf-8")
    runner = Runner(["DB_ENGINE"], [["RuntimeError: DB_ENGINE is required."] + tail])
    runner.exit_code = 0
    run, _ = _run(tmp_path, monkeypatch, runner)
    assert run["is_healthy"] is recovered and len(runner.started) == (3 if recovered else 2)


def test_ci_sidecar_record_belongs_to_the_service(tmp_path, monkeypatch):  # Fix #624
    seen = []
    monkeypatch.setattr(ci_services_sidecar, "for_run", lambda run, repo, infra: seen.append(dict(run)) or [])
    monkeypatch.setattr(named_env_retry, "plan", lambda run, *a: run.update(
        {ci_services_sidecar.ACTIVE_KEY: True, named_env_retry.RETRY_KEY: [["X"]]}) or ({"X": "1"}, "ci") if "X" not in run.get(named_env_retry.ENV_KEY, {}) else None)
    run, _ = _run(tmp_path, monkeypatch, Runner(["X"], [["boom"]]))
    assert run["is_healthy"] is True and not seen[0] and seen[1][ci_services_sidecar.ACTIVE_KEY] is True


def test_rounds_are_bounded(tmp_path, monkeypatch):
    async def always(run_id, request, *a):
        await routes._execute_pipeline(run_id, request)
        return True

    monkeypatch.setattr(routes, "_retry_after_exit", always)
    runner = Runner(["NEVER_SET"], [["boom"]])
    run, _ = _run(tmp_path, monkeypatch, runner)
    assert len(runner.started) == 2 + service_retry.MAX_ROUNDS and run["status"] == StatusEnum.FAILED


def test_other_services_log_is_not_read_as_this_services_error(tmp_path, monkeypatch):
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / ".env.dev").write_text(ENV_DEV, encoding="utf-8")
    runner = Runner(["X"], [["ValueError: boom"]], frontend_noise=DB_ENGINE)
    run, _ = _run(tmp_path, monkeypatch, runner)
    assert len(runner.started) == 2 and run["status"] == StatusEnum.FAILED


def test_missing_django_schema_is_migrated_without_stopping_anything(tmp_path, monkeypatch):
    runner, calls = Runner([], [], error_500=True), []

    def migrate(cmd, **kw):
        calls.append((cmd[1:], kw["env"]["DB_HOST"]))
        runner.error_500, runner.live["r"] = False, True
        return SimpleNamespace(returncode=0, stdout="OK", stderr="")

    monkeypatch.setattr(routes.subprocess, "run", migrate)
    monkeypatch.setattr(routes.step_stream, "run", lambda cmd, **kw: migrate(cmd, **kw).returncode)  # Fix #769
    run, _ = _run(tmp_path, monkeypatch, runner)
    assert calls == [(["manage.py", "migrate", "--noinput"], "127.0.0.1")]
    assert len(runner.started) == 2 and runner.stopped == [] and run["is_healthy"] is True and "app_error" not in run


def test_own_lines_strip_the_prefix():
    logs = ["[SIDECAR] db (postgres:16) started", "[BACKEND :8308] a", "[FRONTEND :5173] b", "[ERROR] c"]
    assert service_retry.own_lines(logs, "[BACKEND :8308] ", True) == ["[SIDECAR] db (postgres:16) started", "a"]
    assert service_retry.own_lines(logs, "[BACKEND :8308] ", False) == ["a"]


def test_frontend_gets_the_backend_address_and_the_port_bridge(tmp_path, monkeypatch):  # Fix #603
    (tmp_path / "README.md").write_text("export NEXT_PUBLIC_API_URL=http://localhost:8000\n", encoding="utf-8")
    (tmp_path / "client.ts").write_text("", encoding="utf-8")
    bridged = []

    async def connect(ui_dir, repo_dir, ui_port, wanted, live, busy, stopped, log):
        bridged.append((ui_dir.name, ui_port, wanted, live, stopped()))

    monkeypatch.setattr(routes.service_links, "connect", connect)
    monkeypatch.setattr(routes.service_links, "iter_repo_files", lambda *a, **k: [tmp_path / "client.ts"])
    monkeypatch.setattr(routes.service_links, "read_text_any", lambda p: "NEXT_PUBLIC_API_URL=http://localhost:8000")
    runner = Runner([], [])
    run, _ = _run(tmp_path, monkeypatch, runner)
    assert runner.envs["r:frontend"]["NEXT_PUBLIC_API_URL"] == "http://localhost:8301"
    assert "NEXT_PUBLIC_API_URL" not in runner.envs["r"] and run["is_healthy"] is True
    assert bridged == [("frontend", 5173, 8301, 8301, False)]
