"""Fix #769 (TruePPM/trueppm b979e59): 195 goclu `migrate` 300 sn'de kesildi, gunlukte tek satir cikti yoktu. Docker/ag yok."""
import asyncio
import subprocess
import sys
import time

import pytest

from backend.api import routes
from backend.services import step_stream
from backend.services.build_progress import EXTEND_MARKER

APPLYING = "import sys,time\nfor i in range({n}):\n    print(f'  Applying projects.{{i:04d}}...', end='', flush=True)\n    time.sleep({s})\n    print(' OK')\n"


def _run(code, log, **kw):
    return step_stream.run([sys.executable, "-c", code], cwd=".", env=dict(__import__("os").environ), log=log, **kw)


def test_lines_arrive_while_the_step_is_running():
    seen = []
    start = time.monotonic()
    assert _run("import time\nprint('once')\ntime.sleep(3)\nprint('sonra')", lambda m: seen.append((m, time.monotonic() - start)), timeout=30) == 0
    assert [m for m, _ in seen] == ["[migrate] once", "[migrate] sonra"] and seen[1][1] - seen[0][1] > 2


def test_timeout_keeps_the_output_and_names_the_unfinished_migration(monkeypatch):
    monkeypatch.setattr(step_stream, "IDLE_S", 0.5)
    seen = []
    code = "import sys,time\nprint('Running migrations:')\nprint('  Applying projects.0042_x...', end='', flush=True)\ntime.sleep(60)"
    start = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        _run(code, seen.append, timeout=3, cap=30)
    assert time.monotonic() - start < 20
    assert seen == ["[migrate] Running migrations:", "[migrate]   Applying projects.0042_x..."]


def test_progress_extends_the_wait_up_to_the_cap(monkeypatch):
    monkeypatch.setattr(step_stream, "STEP_S", 1.0)
    seen = []
    assert _run(APPLYING.format(n=8, s=0.5), seen.append, timeout=1.5, cap=60) == 0
    assert any(x.startswith(EXTEND_MARKER) for x in seen) and "[migrate]   Applying projects.0007... OK" in seen
    with pytest.raises(subprocess.TimeoutExpired):
        _run(APPLYING.format(n=100, s=0.5), seen.append, timeout=1.5, cap=3)


def test_long_output_is_shortened_but_the_end_is_kept(monkeypatch):
    monkeypatch.setattr(step_stream, "MAX_LINES", 5)
    seen = []
    assert _run("for i in range(100): print(i)\nraise SystemExit(3)", seen.append, timeout=30) == 3
    assert seen[:5] == [f"[migrate] {i}" for i in range(5)] and seen[-1] == "[migrate] 99" and len(seen) < 30


def test_missing_program_is_an_oserror():
    with pytest.raises(OSError):
        step_stream.run(["rr-yok-boyle-program"], cwd=".", env={}, log=print, timeout=5)


def test_migrate_uses_the_stream_with_the_known_cap(monkeypatch, tmp_path):
    logs, calls = [], []

    def fake(cmd, **kw):
        calls.append(kw)
        kw["log"]("[migrate]   Applying projects.0042_x...")
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(routes.step_stream, "run", fake)
    assert asyncio.run(routes._run_migrate(["python", "manage.py", "migrate"], tmp_path, {"A": "1"}, logs.append)) is False
    assert calls[0]["timeout"] == 300 and calls[0]["cap"] == 900 and calls[0]["env"]["A"] == "1"
    assert "0042_x" in logs[0] and "[WARNING]" in logs[-1]
