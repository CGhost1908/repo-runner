"""Fix #691: ek arayuzun beklemesi (180 sn) kurulumu ilerledikce uzar; ilerleme yoksa ayni kalir (sahte saat, ag yok).

sbaerlocher/savvy 4866749: pnpm 251/258 paketteyken 180 sn'de kesildi. Arka uc ayni anda gunluge kendi satirlarini yaziyor."""
import asyncio
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import build_progress as bp
from backend.services import companion_frontend as cf
from tools.trials.loop import wait_for_run

PNPM = "[FRONTEND :5173] Progress: resolved 258, reused 0, downloaded 258, added {}"
REAL_WAIT, REAL_PROGRESS = bp.wait_healthy, bp.BuildProgress
BACKEND = '2026/12/25 07:38:50 SELECT count(*) FROM "notifications"'


def _attach(monkeypatch, tmp_path, events, healthy_at, services=(), exits_at=None):
    """routes._attach_frontend -> gercek bekleme zinciri; doner: (acildi mi, gecen sure, gunluk)."""
    clock, logs = SimpleNamespace(t=0.0), []
    run = {"status": StatusEnum.RUNNING, "services": list(services)}

    class Run(dict):
        def get(self, key, default=None):
            return [m for at, m in events if at <= clock.t] if key == "logs" else super().get(key, default)

    async def check(port, timeout_seconds, run_id):
        end = clock.t + timeout_seconds
        while clock.t < end:
            clock.t = min(end, clock.t + 5)
            if clock.t >= healthy_at:
                return True
            await asyncio.sleep(0)
        return False

    async def attach(run_, repo, back, port, approved, tools):
        ok, _ = await tools.wait(SimpleNamespace(port=5173))
        return ok

    async def none(*_a):
        return None

    monkeypatch.setattr(bp, "SAMPLE_S", 0)  # sahte saatte ornekleme her adimda olur
    monkeypatch.setattr(routes.build_progress, "wait_healthy", lambda *a, **k: REAL_WAIT(*a, **{**k, "clock": lambda: clock.t}))
    monkeypatch.setattr(routes.build_progress, "BuildProgress",
                        lambda read, port, **k: REAL_PROGRESS(read, port, lambda: clock.t, **k))
    monkeypatch.setattr(cf, "attach", attach)
    monkeypatch.setattr(routes, "_build_spa_in_project", none)
    monkeypatch.setattr("backend.services.documented_entry.open_path", none)
    proc = SimpleNamespace(poll=lambda: 1 if exits_at is not None and clock.t >= exits_at else None)
    monkeypatch.setattr(routes, "process_runner", SimpleNamespace(
        check_health=check, _processes={"r:frontend": proc}, discover_listening_ports=lambda key: [], stop=lambda key: None))
    monkeypatch.setattr(routes, "active_runs", {"r": Run(run)})
    ok = asyncio.run(routes._attach_frontend("r", RunRequest(port=8301), tmp_path, tmp_path, logs.append))
    return ok, clock.t, logs


def _installing(until):
    return [(t, PNPM.format(t)) for t in range(10, until, 10)] + [(t, BACKEND) for t in range(0, 5000, 7)]


def test_running_install_keeps_the_ui_wait_open(monkeypatch, tmp_path):
    ok, _, logs = _attach(monkeypatch, tmp_path, _installing(230), healthy_at=260)
    assert ok and logs[0].startswith(cf.UI_WAIT_MARKER) and logs[1].startswith(bp.EXTEND_MARKER)


@pytest.mark.parametrize("events", [[], [(t, BACKEND) for t in range(0, 5000, 7)], [(5, PNPM.format(3))]])
def test_without_progress_the_wait_is_unchanged(monkeypatch, tmp_path, events):
    ok, waited, logs = _attach(monkeypatch, tmp_path, events, healthy_at=10**9)
    assert not ok and waited == cf.UI_HEALTH_S and not any(m.startswith(bp.EXTEND_MARKER) for m in logs)


def test_endless_install_and_dead_process_stop(monkeypatch, tmp_path):
    ok, waited, _ = _attach(monkeypatch, tmp_path, _installing(5000), healthy_at=10**9)
    assert not ok and waited <= bp.BUILD_CAP_S
    ok, waited, _ = _attach(monkeypatch, tmp_path, _installing(5000), healthy_at=10**9, exits_at=100)
    assert not ok and waited == cf.UI_HEALTH_S


def test_ui_inside_the_same_container_grows_too(monkeypatch, tmp_path):
    services = [{"extra_ports": {"ui": 5174}}]
    events = [(t, "Progress: resolved 9, reused 0, downloaded 9, added 1") for t in range(10, 230, 10)]
    assert _attach(monkeypatch, tmp_path, events, healthy_at=260, services=services)[0]


def test_trial_loop_follows_the_longer_ui_wait():
    events = [(700, f"{cf.UI_WAIT_MARKER} (en çok 180 sn).")] + [(t, f"{bp.EXTEND_MARKER}: x") for t in range(880, 1500, 60)]
    now = SimpleNamespace(t=0.0)

    def sleep(s):
        now.t += s

    _, _, timed_out, _ = wait_for_run(lambda: {"status": "running", "is_healthy": now.t >= 1520,
                                               "logs": [m for at, m in [(0, "x"), (300, "y"), (600, "z"), *events] if at <= now.t]},
                                      lambda: now.t, sleep, poll=3)
    assert not timed_out
