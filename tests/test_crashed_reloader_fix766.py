"""Fix #766: gelistirme sunucusunun yeniden yukleyicisi cokmus uygulamayi ayakta tutuyorsa kosu, surec bitmis gibi ele alinir.

Satirlar gercek kosulardan: exa-studio/ApiVault b979e59, TruePPM/trueppm 95366e3 (Django), ikp4success/shopasource (uvicorn),
shipkeepdev/shipkeep c3a2e8e (NX). Surec/Docker/ag yok.
"""
import asyncio
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import early_verdict as ev
from backend.services import late_health
from tests.test_multi_service_late_watch_fix606 import Slow, fast  # noqa: F401
from tests.test_multi_service_rule_retry_fix600 import ENV_DEV, _run

REAL_WAIT = routes._wait_port  # `fast` bunu kisaltir
LAUNCH = ["--> Step 4: Launching application (Port: 8301)...", "$ python manage.py runserver 0.0.0.0:8301"]
WATCHING = "Watching for file changes with StatReloader"
FRAMES = ['  File "C:\\x\\.venv\\Lib\\site-packages\\django\\utils\\autoreload.py", line 66, in wrapper', "    fn(*args, **kwargs)"]
DJANGO = [WATCHING, "Exception in thread django-main-thread:", "Traceback (most recent call last):", *FRAMES * 20,
          "ImportError: no pq wrapper available.", "", "During handling of the above exception, another exception occurred:", "",
          "Traceback (most recent call last):", *FRAMES * 20, "ModuleNotFoundError: No module named 'psycopg2'"]
DB_ENGINE = [*DJANGO[:-1], "django.core.exceptions.ImproperlyConfigured: Set the DB_ENGINE environment variable"]
UVICORN = ["INFO:     Started reloader process [27176] using WatchFiles", "Process SpawnProcess-1:", "Traceback (most recent call last):",
           '  File "C:\\x\\Lib\\multiprocessing\\process.py", line 314, in _bootstrap', "    self.run()",
           '  File "C:\\x\\.venv\\Lib\\site-packages\\uvicorn\\_subprocess.py", line 80, in subprocess_started', "    target(sockets=sockets)",
           "Exception: ENV_CONFIGURATION is required."]
NX = ["\x1b[7m\x1b[1m\x1b[36m NX \x1b[39m\x1b[22m\x1b[27m \x1b[1mProcess exited with code 1, waiting for changes to restart...\x1b[22m"]
NODEMON = ["[nodemon] app crashed - waiting for file changes before starting..."]


@pytest.mark.parametrize("lines", [DJANGO, UVICORN, NX, NODEMON, ["Failed running 'src/index.js'. Waiting for file changes before restarting..."],
                                   ["failed to build, error: exit status 1"]])
def test_crash_that_waits_for_a_file_change_is_final_after_the_grace(lines):
    now = [0.0]
    settled = ev.watcher({"logs": LAUNCH + lines}, lambda: now[0])
    assert settled() is False
    now[0] = ev.RELOADER_GRACE_S
    assert settled() is True
    assert ev.crashed_reloader(LAUNCH + lines)


@pytest.mark.parametrize("lines", [
    [WATCHING, "Performing system checks..."],
    DJANGO[:20],                                                       # traceback henuz bitmedi
    DJANGO + ["C:\\x\\app\\models.py changed, reloading.", WATCHING],       # yeniden yuklendi
    NODEMON + ["[nodemon] restarting due to changes...", "[nodemon] starting `node dist/main.js`"],
    UVICORN[:1] + ["Process SpawnProcess-3:", "Traceback (most recent call last):", '  File "/app/pool.py", line 3, in work',
                   "ValueError: x"],                                   # uygulamanin kendi alt sureci
    ["[1] [nodemon] app crashed - waiting for file changes before starting..."],  # birlikte calisan oteki surec portu acabilir
    ["@gratis-gis/portal-api:dev: Failed running 'dist/main.js'. Waiting for file changes before restarting..."],
])
def test_running_restarted_or_partial_output_is_not_final(lines):
    now = [0.0]
    settled = ev.watcher({"logs": LAUNCH + lines}, lambda: now[0])
    settled()
    now[0] = 1000.0
    assert settled() is False


def test_previous_launch_does_not_count():
    assert ev.crashed_reloader(LAUNCH + DJANGO + LAUNCH) is None


def test_each_service_is_judged_by_its_own_last_launch():
    def of(role, port, lines):
        return [f"--> Step 4 [{role} :{port}]: Launching $ x", *[f"[{role} :{port}] {ln}" for ln in lines]]

    now = [0.0]
    run = {"logs": of("BACKEND", 8301, DJANGO) + of("FRONTEND", 5173, ["VITE ready"])}
    backend, frontend = (ev.service_watcher(run, p, lambda: now[0]) for p in (8301, 5173))
    assert (backend(), frontend()) == (False, False)
    now[0] = ev.RELOADER_GRACE_S
    assert (backend(), frontend()) == (True, False)
    run["logs"] += of("BACKEND", 8301, [WATCHING])
    assert backend() is False


@pytest.mark.parametrize("services", [[], ["a", "b"]])
def test_long_container_wait_is_cut(monkeypatch, services):
    tag = "[BACKEND :8301] " if services else ""
    head = ["--> Step 4 [BACKEND :8301]: Launching $ docker run x"] if services else LAUNCH
    run = {"logs": head + [tag + ln for ln in DJANGO], "status": StatusEnum.RUNNING, "services": services}

    async def check_health(port, timeout_seconds=5.0, run_id=None):
        await asyncio.sleep(timeout_seconds)
        return True

    monkeypatch.setattr(ev, "RELOADER_GRACE_S", 0.0)
    monkeypatch.setattr(routes, "active_runs", {"r": run})
    monkeypatch.setattr(routes, "process_runner", SimpleNamespace(check_health=check_health))
    assert asyncio.run(asyncio.wait_for(REAL_WAIT(8301, "r", 900.0, print, None), 20)) is False


def test_late_watch_sees_a_long_traceback():
    said = []
    out = asyncio.run(late_health.watch({"logs": LAUNCH + DJANGO + ["--> [x]"] * 40}, "r", SimpleNamespace(poll=lambda: None), 8301,
                                        None, said.append, lambda: None, said.append))
    assert out == "crashed" and "django-main-thread" in said[0]


@pytest.mark.parametrize("handled,status", [(True, StatusEnum.RUNNING), (False, StatusEnum.FAILED)])
def test_single_service_goes_through_the_exit_rules_after_the_process_is_stopped(tmp_path, monkeypatch, handled, status):
    (tmp_path / "main.py").write_text("print('x')\n", encoding="utf-8")
    order, tasks = [], []
    monkeypatch.setattr(routes.process_runner, "start", lambda *a, log_cb=None, **k: [log_cb(x) for x in DJANGO] and
                        SimpleNamespace(poll=lambda: None, returncode=None))
    monkeypatch.setattr(routes.process_runner, "free_port", lambda *a, **k: None)
    monkeypatch.setattr(routes.process_runner, "stop", lambda *a, **k: order.append("stop"))
    monkeypatch.setattr(routes.env_manager, "install_dependencies", lambda *a, **k: True)
    monkeypatch.setattr(late_health, "start", tasks.append)

    async def not_yet(port, *_a, **_k):
        return False, port

    async def retry(*_a):
        order.append("retry")
        return handled

    async def go():
        await routes._execute_pipeline("t766", RunRequest(local_path=str(tmp_path), port=8999, custom_run_command="python main.py"))
        order.clear()
        await tasks[0]
        return routes.active_runs["t766"]["status"]

    monkeypatch.setattr(routes, "_health_with_port_discovery", not_yet)
    monkeypatch.setattr(routes, "_retry_after_exit", retry)
    monkeypatch.setitem(routes.active_runs, "t766", {"status": StatusEnum.CLONING, "logs": [], "port": 8999, "framework": None,
                                                     "is_healthy": False})
    assert asyncio.run(go()) == status and order == ["stop", "retry"]


class Reloader(Slow):
    """Surec hic bitmez; `dies_at`. denetimde gunluge cokme yazilir."""

    def start(self, *args, **kwargs):
        proc = super().start(*args, **kwargs)
        proc.poll = lambda: None
        return proc


def test_one_of_several_services_goes_through_the_exit_rules(tmp_path, monkeypatch, fast):  # noqa: F811
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / ".env.dev").write_text(ENV_DEV, encoding="utf-8")
    runner = Reloader(dies_at=5, dies=DB_ENGINE)
    run, _ = _run(tmp_path, monkeypatch, runner)
    assert [k for k, _ in runner.started] == ["r", "r:frontend", "r"] and run["is_healthy"] is True


def test_service_without_a_matching_rule_fails_once(tmp_path, monkeypatch, fast):  # noqa: F811
    runner = Reloader(dies_at=5, dies=DJANGO)
    run, _ = _run(tmp_path, monkeypatch, runner)
    assert run["status"] == StatusEnum.FAILED and sum("izleyici süreç" in x for x in run["logs"]) == 1
