"""routes.py siniflandirma akisi: /api/run -> _execute_pipeline -> /api/status/{run_id} "logs".

Erken cikan surecin ipucu (Fix #53 OOM 'Ortamsal (bellek)' > Fix #34 zorunlu arguman) ve Fix #46 BatBadBut
reddi uc noktadan dogrulanir. Gercek surec, ag ve uyku yok: test_routes_pipeline.py'deki sahteler kullanilir;
surec ciktisi sahte runner'in start()'inda log_cb ile uretilir.
"""
import os
from types import SimpleNamespace

import pytest

from backend.services import process_runner as process_runner_module
from backend.services.process_runner import ProcessRunner
from tests.test_routes_pipeline import (  # noqa: F401  (pytest fixture'lari ad ile bulur)
    FakeProcess, FakeRunner, _fastapi_repo,
    client, fake_clock, fake_env, fake_meta, fake_runner, no_real_spawn, pipeline_done, quiet_detector, registry,
)

OOM_PREFIX = "Ortamsal (bellek)"
USAGE_HINT_PREFIX = "Uygulama zorunlu bir argüman bekliyor"


class ScriptedRunner(FakeRunner):
    """start() verilen satirlari log_cb'ye yazar ve returncode'u ayarlar (None = surec hala calisiyor)."""

    def __init__(self, lines, returncode):
        super().__init__(healthy=False)  # port hic cevap vermez: erken cikis / bekleme dallari
        self.lines, self.returncode = list(lines), returncode

    def start(self, run_id, cmd, cwd, log_cb=None, extra_env=None):
        proc = super().start(run_id, cmd, cwd, log_cb, extra_env)
        for line in self.lines:
            if log_cb:
                log_cb(line)
        proc.returncode = self.returncode
        return proc


def _run(client, pipeline_done, repo, port):
    res = client.post("/api/run", json={"local_path": str(repo), "port": port})
    assert res.status_code == 200 and res.json()["status"] == "started"
    run_id = res.json()["run_id"]
    pipeline_done(run_id)
    status = client.get(f"/api/status/{run_id}")
    assert status.status_code == 200
    return status.json()


def _hints(data):
    return [line for line in data["logs"] if line.startswith("[HINT] ")]


@pytest.fixture
def scripted(monkeypatch):
    def install(lines, returncode):
        runner = ScriptedRunner(lines, returncode)
        monkeypatch.setattr("backend.api.routes.process_runner", runner)
        return runner
    return install


def test_heap_limit_early_exit_reports_oom(client, scripted, tmp_path, pipeline_done, fake_meta):
    runner = scripted(["<--- Last few GCs --->",
                       "FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory"], 134)
    data = _run(client, pipeline_done, _fastapi_repo(tmp_path), 8771)

    assert len(runner.started) == 1
    assert data["status"] == "failed" and data["is_healthy"] is False
    assert any("Exit code: 134" in line for line in data["logs"])
    hints = _hints(data)
    assert len(hints) == 1 and hints[0].startswith(f"[HINT] {OOM_PREFIX}")
    assert "FATAL ERROR: Reached heap limit" in hints[0] or "JavaScript heap out of memory" in hints[0]
    assert fake_meta[-1]["status"] == "FAILED"


def test_exit_137_without_oom_text_reports_oom(client, scripted, tmp_path, pipeline_done):
    scripted(["Starting server...", "loading index"], 137)
    data = _run(client, pipeline_done, _fastapi_repo(tmp_path), 8772)

    assert data["status"] == "failed"
    assert any("Exit code: 137" in line for line in data["logs"])
    hints = _hints(data)
    assert len(hints) == 1 and hints[0].startswith(f"[HINT] {OOM_PREFIX}") and "exit 137" in hints[0]


@pytest.mark.parametrize("lines", [
    ["usage: charond [-h] --postgres-address ADDR"],
    ["Error: Missing required option '--config'"],
    ["flag provided but not defined: -listen"],
])
def test_usage_or_missing_option_gets_fix34_hint_not_oom(client, scripted, tmp_path, pipeline_done, lines):
    scripted(lines, 2)
    data = _run(client, pipeline_done, _fastapi_repo(tmp_path), 8773)

    assert data["status"] == "failed"
    hints = _hints(data)
    assert len(hints) == 1 and hints[0].startswith(f"[HINT] {USAGE_HINT_PREFIX}")
    assert not any(OOM_PREFIX in line for line in data["logs"])


def test_oom_wins_over_usage_text_in_same_tail(client, scripted, tmp_path, pipeline_done):
    """Fix #53 onceligi: kuyrukta usage metni olsa da OOM, Fix #34 ipucu yazilmaz."""
    scripted(["usage: app [options]", "java.lang.OutOfMemoryError: Java heap space"], 1)
    data = _run(client, pipeline_done, _fastapi_repo(tmp_path), 8774)

    hints = _hints(data)
    assert len(hints) == 1 and hints[0].startswith(f"[HINT] {OOM_PREFIX}")
    assert not any(USAGE_HINT_PREFIX in line for line in data["logs"])


def test_normal_output_running_process_has_no_error(client, scripted, tmp_path, pipeline_done, fake_meta):
    """Port cevap vermese de surec calisiyorsa: hata/ipucu yok, durum 'running'."""
    scripted(["INFO:     Started server process", "INFO:     Waiting for application startup."], None)
    data = _run(client, pipeline_done, _fastapi_repo(tmp_path), 8775)

    assert data["status"] == "running" and data["is_healthy"] is False
    assert _hints(data) == []
    assert not any(line.startswith("[ERROR]") for line in data["logs"])
    assert not any(OOM_PREFIX in line or USAGE_HINT_PREFIX in line for line in data["logs"])
    assert any("Process spawned (PID active)" in line for line in data["logs"])
    assert fake_meta == []


@pytest.mark.skipif(os.name != "nt", reason="Fix #46 .cmd/.bat koruması yalnız Windows'ta etkin")
def test_fix46_unsafe_cmd_shim_is_refused_without_spawning(client, monkeypatch, tmp_path, pipeline_done,
                                                           fake_runner, fake_meta):
    """Gercek ProcessRunner.start: Güvenlik reddi Turkce loglanir, Popen hic cagrilmaz."""
    popen_calls: list = []

    def recording_popen(*a, **k):
        popen_calls.append(a)
        raise AssertionError("Popen cagrilmamaliydi")

    monkeypatch.setattr(process_runner_module, "subprocess",
                        SimpleNamespace(Popen=recording_popen, run=recording_popen, PIPE=-1, STDOUT=-2, DEVNULL=-3))
    real = ProcessRunner()
    monkeypatch.setattr(fake_runner, "start", real.start)

    repo = _fastapi_repo(tmp_path)
    res = client.post("/api/run", json={"local_path": str(repo), "port": 8776,
                                        "custom_install_command": "",
                                        "custom_run_command": "tool.cmd --name a&calc"})
    run_id = res.json()["run_id"]
    pipeline_done(run_id)
    data = client.get(f"/api/status/{run_id}").json()

    assert popen_calls == [] and real._processes == {}
    assert data["status"] == "failed"
    errors = [line for line in data["logs"] if "Güvenlik:" in line]
    assert len(errors) == 1 and errors[0].startswith("[ERROR] ")
    assert "izin verilmeyen karakter (&)" in errors[0] and "Komut çalıştırılmadı." in errors[0]
    assert fake_runner.health_checks == []
    assert [r["status"] for r in fake_meta] == ["FAILED"]
