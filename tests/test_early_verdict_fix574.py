"""Fix #574/#575: sonucu gunlukten belli olan kapsayici beklemesi erken biter ve mevcut yeniden denemeye baglanir."""
import asyncio
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest, ServiceConfig, StatusEnum
from backend.services import build_progress as bp
from backend.services import early_verdict as ev
from backend.services import late_health

RUN = "docker run --rm --name rr_g_8308 -p 8308:8308 -e PORT=8308 -e HOST=0.0.0.0 node:24 sh -c pnpm start"
# green-ecolution 4c206d0 gunlugunun son satirlari
VITE = ["--> Step 4: Launching application (Port: 8308)...", f"$ {RUN}", "--> Performing port health check...",
        "$ node scripts/start.mjs", "  \x1b[32m➜\x1b[39m  \x1b[1mLocal\x1b[22m:   https://localhost:\x1b[1m5173\x1b[22m/",
        "  ➜  Network: https://172.17.0.3:5173/  eth0"]
# datacube-ows 4c206d0
GUNICORN = ["--> Step 4: Launching application (Port: 8301)...", "$ docker run --rm -p 8301:8000 -e PORT=8000 rr_datacubeows",
            "[2026-12-24 16:05:41 +0000] [8] [INFO] Listening at: http://0.0.0.0:8000 (8)"]
CYCLE = ["[2026-12-24 16:21:18,508] [ERROR] DATACUBE_OWS_CFG environment variable not set.",
         "[2026-12-24 16:21:18 +0000] [211] [INFO] Worker exiting (pid: 211)",
         "[2026-12-24 16:21:19 +0000] [8] [ERROR] Worker (pid:209) exited with code 1.",
         "[2026-12-24 16:21:19 +0000] [273] [INFO] Booting worker with pid: 273"]


def test_other_port_is_final_only_after_the_grace_period():
    now = [0.0]
    settled = ev.watcher({"logs": VITE}, lambda: now[0])
    assert settled() is False
    now[0] = ev.OTHER_PORT_GRACE_S
    assert settled() is True
    assert ev.watcher({"logs": VITE, "container_web_port_retry": 5173}, lambda: 0.0)() is False


@pytest.mark.parametrize("cycles,expected", [(ev.DEAD_WORKERS, True), (2, False)])
def test_dying_workers(cycles, expected):
    assert ev.watcher({"logs": GUNICORN + CYCLE * cycles})() is expected
    assert ev.watcher({"logs": GUNICORN + CYCLE * cycles + GUNICORN})() is False  # yeni deneme temiz baslar


@pytest.mark.asyncio
async def test_the_long_wait_is_cut():
    async def check(seconds):
        await asyncio.sleep(seconds)
        return True

    progress = bp.BuildProgress(lambda: [], 8308)
    assert await asyncio.wait_for(bp.wait_healthy(check, progress, 900.0, lambda: True, print, settled=lambda: True), 5) is False
    assert await bp.wait_healthy(check, progress, 0.01, lambda: True, print, settled=lambda: False) is True


@pytest.mark.asyncio
async def test_background_watch_reports_the_crash_loop():
    said = []
    out = await late_health.watch({"logs": GUNICORN + CYCLE * 10}, "r", SimpleNamespace(poll=lambda: None), 8301,
                                  None, said.append, lambda: None, said.append)
    assert out == "crashed" and "işçi" in said[0]


@pytest.mark.asyncio
async def test_a_service_moved_to_a_container_still_gets_the_port_retry(tmp_path, monkeypatch):
    """Gercek kosuda algilanan cati "node", kosan servis "node_docker" idi; kural bu yuzden hic calismiyordu."""
    started, runs = [], {"g": {"status": StatusEnum.RUNNING, "logs": list(VITE)}}

    async def pipeline(run_id, req):
        started.append(req.services[0])

    monkeypatch.setattr(routes, "active_runs", runs)
    monkeypatch.setattr(routes, "_execute_pipeline", pipeline)
    monkeypatch.setattr(routes.process_runner, "stop", lambda *a: True)
    req = RunRequest(port=8308, services=[ServiceConfig(id="backend", role="backend", name="s", framework="node_docker",
                                                        working_dir=".", run_command=RUN, port=8308)])
    info = SimpleNamespace(framework="node", install_command=None, run_command=RUN)
    assert await routes._try_container_web_port_retry("g", req, tmp_path, tmp_path, info, print) is True
    assert "-p 8308:5173 -e PORT=5173" in started[0].run_command and started[0].framework == "node_docker"
