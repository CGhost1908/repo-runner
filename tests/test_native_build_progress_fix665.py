"""Fix #665: yerel calistirma adimindaki derleme de beklemeyi uzatir (Crossmint/crossmint-sdk 95366e3). Surec ve ag yok."""
import asyncio

import pytest

from backend.services import build_progress, late_health
from backend.services.build_progress import EXTEND_MARKER, BuildProgress

LAUNCH = "--> Step 4: Launching application (Port: 3005)..."
# Gercek siralama: DTS basladiktan sonra ESM bitti, ardindan gunluk sustu
TSUP = ["\x1b[32mESM\x1b[39m Build start", "CJS Build start", "\x1b[32mCJS\x1b[39m \u26a1\ufe0f Build success in 3624ms",
        "DTS Build start", "ESM dist\\types\\hosted\\index.js.map     71.00 B", "\x1b[32mESM\x1b[39m \u26a1\ufe0f Build success in 3753ms"]
DTS_DONE = "DTS \u26a1\ufe0f Build success in 49852ms"


class Proc:
    def poll(self):
        return None


def _watch(monkeypatch, logs, opens_at=None, events=None):
    monkeypatch.setattr(late_health, "POLL_S", 0)
    now, out = [0.0], []
    run = {"status": "running", "logs": list(logs)}

    async def check(port, timeout_seconds, run_id):
        now[0] += timeout_seconds
        for at in [t for t in (events or {}) if t <= now[0]]:
            run["logs"].append(events.pop(at))
        return opens_at is not None and now[0] >= opens_at

    def log(line):
        out.append((now[0], line))
        run["logs"].append(line)

    result = asyncio.run(late_health.watch(run, "r", Proc(), 3005, check, log, lambda: None, lambda _m: None, clock=lambda: now[0]))
    return result, now[0], out


def test_silent_type_build_in_the_run_step_extends_the_wait(monkeypatch):
    result, at, out = _watch(monkeypatch, [LAUNCH, *TSUP], opens_at=900)
    assert result == "healthy" and at >= 900
    first = next(t for t, line in out if line.startswith(EXTEND_MARKER))
    assert first <= late_health.LATE_HEALTH_S - 40  # dongu kendi sinirini urunun suresi dolmadan uzatir


def test_wait_ends_after_the_build_goes_idle(monkeypatch):
    result, at, _out = _watch(monkeypatch, [LAUNCH, *TSUP], events={100.0: DTS_DONE})
    assert result == "timeout" and 400 <= at <= 480


def test_the_upper_limit_is_the_container_limit(monkeypatch):
    result, at, out = _watch(monkeypatch, [LAUNCH, *TSUP])
    assert result == "timeout" and at <= build_progress.BUILD_CAP_S + late_health.CHECK_WINDOW_S
    assert out[-1][1].startswith("[ERROR] 2700 sn")


@pytest.mark.parametrize("logs", [
    ["Progress: resolved 900", "added 900 packages in 2m", LAUNCH, "Server starting"],  # kurulum izi baslatmadan once
    [LAUNCH, "[WAIT] Downloading / installing packages... (4s elapsed)"],
    [LAUNCH],
], ids=["kurulum-izi", "kendi-satiri", "bos"])
def test_without_build_lines_the_limit_is_unchanged(monkeypatch, logs):
    result, at, out = _watch(monkeypatch, logs)
    assert result == "timeout" and at <= 310 and not any(EXTEND_MARKER in line for _t, line in out)


@pytest.mark.parametrize("end", [DTS_DONE, "DTS Build error", "Error: error occurred in dts build"])
def test_type_build_is_open_until_it_ends(end):
    now, logs = [0.0], list(TSUP)
    progress = BuildProgress(lambda: logs, 3005, lambda: now[0])
    progress.observe()
    now[0] = 1000
    assert progress.active()
    logs.append(end)
    progress.observe()
    now[0] = 1000 + build_progress.BUILD_IDLE_S + 1
    assert not progress.active()
