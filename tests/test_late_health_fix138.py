"""Fix #138: ilk saglik kontrolunden sonra arka plan izleme."""
import asyncio

from backend.services import late_health


class Proc:
    def __init__(self, codes):
        self.codes = list(codes)

    def poll(self):
        return self.codes.pop(0) if len(self.codes) > 1 else self.codes[0]


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _run(run, proc, health_results, budget=300.0, monkeypatch=None):
    clock = Clock()
    seen = {"ok": 0, "fail": [], "log": [], "run_ids": []}
    results = list(health_results)

    async def check(port, timeout_seconds, run_id):
        seen["run_ids"].append(run_id)
        clock.t += timeout_seconds
        return results.pop(0) if results else False

    async def go():
        return await late_health.watch(
            run, "r1", proc, 8000, check, seen["log"].append,
            on_healthy=lambda: seen.__setitem__("ok", seen["ok"] + 1),
            on_failed=seen["fail"].append, budget_s=budget, clock=clock)

    return asyncio.run(go()), seen


def test_late_success_is_recorded(monkeypatch):
    monkeypatch.setattr(late_health, "POLL_S", 0)
    out, seen = _run({"status": "running", "logs": []}, Proc([None]), [False, False, True])
    assert out == "healthy" and seen["ok"] == 1 and seen["run_ids"] == ["r1", "r1", "r1"]


def test_nonzero_exit_fails(monkeypatch):
    monkeypatch.setattr(late_health, "POLL_S", 0)
    out, seen = _run({"status": "running", "logs": []}, Proc([None, 1]), [False])
    assert out == "exited" and "Exit code: 1" in seen["fail"][0]


def test_crash_waiting_watcher_fails(monkeypatch):
    # saccofrancesco/supremebot (uvicorn --reload), nodemon
    monkeypatch.setattr(late_health, "POLL_S", 0)
    for line in ("ERROR:    Application startup failed. Exiting.",
                 "[nodemon] app crashed - waiting for file changes before starting...",
                 "Failed running 'src/index.js'. Waiting for file changes before restarting..."):
        out, seen = _run({"status": "running", "logs": ["x", line]}, Proc([None]), [False])
        assert out == "crashed" and seen["fail"]


def test_exit0_waits_for_port_without_run_id_then_fails(monkeypatch):
    # una-ui: start = "echo 'No start script defined'"
    monkeypatch.setattr(late_health, "POLL_S", 0)
    out, seen = _run({"status": "running", "logs": []}, Proc([0]), [])
    assert out == "exited0" and "0 koduyla" in seen["fail"][0]
    assert set(seen["run_ids"]) == {None}
    # arka plana ayrilan baslatici: port sonradan acilir
    out, seen = _run({"status": "running", "logs": []}, Proc([0]), [False, True])
    assert out == "healthy"


def test_timeout_and_stopped(monkeypatch):
    monkeypatch.setattr(late_health, "POLL_S", 0)
    run = {"status": "running", "logs": []}
    out, seen = _run(run, Proc([None]), [], budget=30)
    assert out == "timeout" and run["health_timeout"] is True and not seen["fail"]
    from backend.models import StatusEnum
    out, _ = _run({"status": StatusEnum.STOPPED, "logs": []}, Proc([None]), [])
    assert out == "stopped"
