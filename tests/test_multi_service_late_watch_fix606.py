"""Fix #606: cok servisli kosuda yavas acilan ama yasayan servis, tek servisli kosunun gec izlemesiyle (#138) beklenir.

Kanit: davidefiocco/streamlit-fastapi-model-serving; `server.py` ice aktarilirken `torch.hub.load` modeli indiriyor, port
ondan sonra aciliyor. Surec/Docker/ag yok.
"""
import pytest

from backend.api import routes
from backend.models import StatusEnum
from backend.services import late_health
from tests.test_multi_service_rule_retry_fix600 import ENV_DEV, DB_ENGINE, Runner, _run

DOWNLOAD = ['Downloading: "https://github.com/pytorch/vision/zipball/v0.10.0" to C:\\Users\\x/.cache\\torch\\hub\\v0.10.0.zip']


class Slow(Runner):
    """Arka uc `opens_at`. saglik denetiminde port acar; `dies_at`. denetimde `dies` satirlariyla duser (None: olmaz)."""

    def __init__(self, opens_at=None, dies_at=None, dies=(), alt_port=None, crash_line=None):
        super().__init__([], [])
        self.opens_at, self.dies_at, self.dies, self.alt_port = opens_at, dies_at, dies, alt_port
        self.checks, self.code, self.crash_line, self.seen, self.on_check = 0, None, crash_line, [], None

    def start(self, key, cmd, cwd, log_cb=None, extra_env=None):
        proc = super().start(key, cmd, cwd, log_cb, extra_env)
        if key != "r":
            return proc
        for ln in DOWNLOAD:
            log_cb(ln)
        self.checks, self.code, self.log = 0, None, log_cb
        self.live[key] = "DB_ENGINE" in self.envs[key]
        proc.poll = lambda: self.code
        return proc

    def discover_listening_ports(self, key):
        return [self.alt_port] if self.alt_port and key == "r" else []

    async def check_health(self, port, timeout_seconds=5.0, run_id=None):
        if run_id != "r" or self.live["r"]:
            return self.live.get(run_id, False)
        self.checks += 1
        self.seen.append((routes.active_runs["r"].get("is_healthy"), routes.active_runs["r"]["status"]))
        if self.on_check:
            self.on_check(self.checks)
        if self.checks == self.dies_at:
            for ln in self.dies:
                self.log(ln)
            self.code = 1
        if self.opens_at and self.checks >= self.opens_at:
            return port == (self.alt_port or 8301)
        return False


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(late_health, "POLL_S", 0.0)
    monkeypatch.setattr(late_health, "DISCOVER_EVERY_S", 0.0)
    monkeypatch.setattr(late_health.port_adoption, "QUIET_S", 0)  # Fix #663
    monkeypatch.setattr(routes, "_health_timeout", lambda fw: 0)
    monkeypatch.setattr(routes, "_wait_port", lambda port, rid, t, log, err: routes.process_runner.check_health(port, run_id=rid))


def test_slow_backend_is_waited_for_and_the_run_is_not_judged_meanwhile(tmp_path, monkeypatch):
    runner = Slow(opens_at=6)
    run, _ = _run(tmp_path, monkeypatch, runner)
    assert run["is_healthy"] is True and run["status"] == StatusEnum.RUNNING and "health_timeout" not in run
    assert len(runner.started) == 2 and runner.stopped == []
    assert {h for h, _ in runner.seen} <= {None, False} and {s for _, s in runner.seen} == {StatusEnum.RUNNING}


def test_upper_limit_stays_and_a_live_frontend_is_not_success(tmp_path, monkeypatch):
    monkeypatch.setattr(late_health, "LATE_HEALTH_S", 0.3)
    run, _ = _run(tmp_path, monkeypatch, Slow())
    assert run["is_healthy"] is False and run["status"] == StatusEnum.FAILED


def test_late_exit_goes_through_the_same_rules(tmp_path, monkeypatch):
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / ".env.dev").write_text(ENV_DEV, encoding="utf-8")
    runner = Slow(dies_at=5, dies=DB_ENGINE)
    run, _ = _run(tmp_path, monkeypatch, runner)
    assert [k for k, _ in runner.started] == ["r", "r:frontend", "r"] and run["is_healthy"] is True


def test_late_port_is_adopted(tmp_path, monkeypatch):
    run, _ = _run(tmp_path, monkeypatch, Slow(opens_at=6, alt_port=8000))
    assert run["is_healthy"] is True and run["services"][0]["port"] == 8000


def test_stop_while_waiting_is_not_overwritten(tmp_path, monkeypatch):
    runner = Slow()
    runner.on_check = lambda n: routes.active_runs["r"].update(status=StatusEnum.STOPPED) if n == 5 else None
    run, _ = _run(tmp_path, monkeypatch, runner)
    assert run["status"] == StatusEnum.STOPPED


def test_view_reads_only_the_services_lines():
    run = {"status": "running", "logs": []}
    view = late_health.ServiceView(run, lambda: ["own"])
    view["health_timeout"] = True
    run["status"] = "stopped"
    assert view.get("logs") == ["own"] and view.get("status") == "stopped" and "health_timeout" not in run
