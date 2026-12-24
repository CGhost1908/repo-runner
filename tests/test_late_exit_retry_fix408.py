"""Fix #408: ilk saglik beklemesinden SONRA hata koduyla cikan surec de tek seferlik yeniden denemelerden gecer."""
import asyncio

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import late_health


class _Proc:
    """Ilk saglik beklemesi boyunca canli, arka plan izlemesinde verilen kodla biten surec."""

    def __init__(self, code):
        self.returncode, self._code = None, code

    def poll(self):
        return self.returncode

    def finish(self):
        self.returncode = self._code


def _run(tmp_path, monkeypatch, code, retry_result):
    (tmp_path / "main.py").write_text("print('x')\n", encoding="utf-8")
    proc, retries, tasks, run_id = _Proc(code), [], [], "t408"
    monkeypatch.setattr(routes.process_runner, "start", lambda *a, **k: proc)
    monkeypatch.setattr(routes.process_runner, "free_port", lambda *a, **k: None)
    monkeypatch.setattr(routes.env_manager, "install_dependencies", lambda *a, **k: True)

    async def not_yet(port, *_a, **_k):
        return False, port

    async def retry(*args):
        retries.append(args)
        return retry_result

    monkeypatch.setattr(routes, "_health_with_port_discovery", not_yet)
    monkeypatch.setattr(routes, "_retry_after_exit", retry)
    monkeypatch.setattr(late_health, "EXIT0_PORT_GRACE_S", 0.0)
    monkeypatch.setattr(late_health, "start", tasks.append)

    async def go():
        await routes._execute_pipeline(run_id, RunRequest(
            local_path=str(tmp_path), port=8999, custom_run_command="python main.py"))
        assert retries == [] and len(tasks) == 1, routes.active_runs[run_id]["logs"]
        proc.finish()
        await tasks[0]
        return routes.active_runs[run_id]["status"]

    routes.active_runs[run_id] = {"status": StatusEnum.CLONING, "logs": [], "port": 8999, "framework": None, "is_healthy": False}
    try:
        return asyncio.run(go()), retries
    finally:
        routes.active_runs.pop(run_id, None)


@pytest.mark.parametrize("handled,status", [(True, StatusEnum.RUNNING), (False, StatusEnum.FAILED)])
def test_late_nonzero_exit_goes_through_the_retry_chain(tmp_path, monkeypatch, handled, status):
    final, retries = _run(tmp_path, monkeypatch, 1, handled)
    assert len(retries) == 1 and final == status


def test_late_clean_exit_is_failed_without_retry(tmp_path, monkeypatch):
    final, retries = _run(tmp_path, monkeypatch, 0, True)
    assert retries == [] and final == StatusEnum.FAILED


def test_chain_stops_at_first_match(monkeypatch):
    called = []

    def fake(name, result):
        async def attempt(*_a):
            called.append(name)
            return result
        return attempt

    monkeypatch.setattr(routes, "_try_spawn_shim_retry", fake("shim", False))
    monkeypatch.setattr(routes, "_try_container_retry", fake("container", False))
    monkeypatch.setattr(routes, "_try_repo_env_file_retry", fake("envfile", False))
    monkeypatch.setattr(routes, "_try_missing_env_retry", fake("env", False))
    monkeypatch.setattr(routes, "_try_hugo_version_retry", fake("hugo", True))
    monkeypatch.setattr(routes, "_try_go_runtime_retry", fake("go", True))
    assert asyncio.run(routes._retry_after_exit("x", None, None, None, None, print)) is True
    assert called == ["shim", "container", "envfile", "env", "hugo"]
