"""Fix #838: sunucu istegi kabul edip ilk sayfayi hazirlarken bekleme suresi bitmez (OregonDigital/OD2)."""
import asyncio

import pytest

from backend.services import build_progress, late_health, process_runner


class Alive:
    def poll(self):
        return None


def _watch(preparing, answer_at=None, monkeypatch=None):
    now = {"t": 0.0}

    async def check(port, timeout_seconds, run_id=None):
        now["t"] += timeout_seconds
        return False

    async def answer(port):
        while answer_at is None or now["t"] < answer_at:
            await asyncio.sleep(0)
        return True

    async def no_sleep(seconds, real=asyncio.sleep):
        await real(0)

    monkeypatch.setattr(late_health.asyncio, "sleep", no_sleep)
    logs = []
    outcome = asyncio.run(late_health.watch(
        {"status": "running", "logs": []}, "r", Alive(), 8308, check, logs.append, lambda: None, logs.append,
        clock=lambda: now["t"], answer=answer, last_status=lambda: None, preparing=lambda: preparing(now["t"])))
    return outcome, now["t"], logs


def test_page_finished_after_the_budget_is_accepted(monkeypatch):
    outcome, waited, logs = _watch(lambda t: t > 140, answer_at=500, monkeypatch=monkeypatch)
    assert outcome == "healthy" and waited >= 500
    assert any(line.startswith(build_progress.EXTEND_MARKER) for line in logs)  # deneme dongusu de bu satirla uzar


@pytest.mark.parametrize("preparing", [lambda t: False, lambda t: 140 < t < 200])
def test_silent_server_still_times_out(preparing, monkeypatch):
    outcome, waited, _ = _watch(preparing, monkeypatch=monkeypatch)
    assert outcome == "timeout" and waited < late_health.LATE_HEALTH_S + build_progress.STEP_S


def test_only_an_accepted_and_recent_request_counts():
    async def ask():
        runner = process_runner.ProcessRunner()
        now = asyncio.get_running_loop().time()
        out = [runner.preparing_page("r", 600)]
        for age in (1.0, 30.0, 700.0):
            runner._patient_since["r"] = now - age
            out.append(runner.preparing_page("r", 600))
        return out

    assert asyncio.run(ask()) == [False, False, True, False]
