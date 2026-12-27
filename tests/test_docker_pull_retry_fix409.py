"""Fix #409: imaj indirmesindeki gecici ag hatasi -> ayni komut bir kez; kalici hatalar yeniden denenmez."""
import asyncio

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services.docker_pull_retry import has_signature

# shipkeepdev__shipkeep__380951c.log:301-305 (imzali URL'nin ortasi kisaltildi)
LOG = [
    "[INFO] Process spawned (PID active). Awaiting port response: http://localhost:8308",
    'failed to copy: httpReadSeeker: failed open: failed to do request: Get "https://production.cloudfront.docker.com/'
    'registry-v2/docker/registry/v2/blobs/sha256/96/9615db73/data?Expires=1798059496&Signature=QRCd404tJmd8&Key-Pair-Id='
    'K31B9XRZB58O8Z": context deadline exceeded',
    "[ELIFECYCLE] Command failed with exit code 1.",
    "[ERROR] Application process exited unexpectedly (Exit code: 1).",
]


def test_retry_runs_the_same_command_once(tmp_path, monkeypatch):
    seen, logged = [], []

    async def fake_exec(run_id, req):
        seen.append(req)

    monkeypatch.setattr(routes, "_execute_pipeline", fake_exec)
    stack = type("S", (), {"framework": "node", "install_command": "pnpm install", "run_command": "pnpm run dev"})()
    routes.active_runs["t409"] = {"status": StatusEnum.RUNNING, "logs": list(LOG), "port": 8308}
    try:
        args = ("t409", RunRequest(repo_url="https://example.invalid/o/r", port=8308), tmp_path, tmp_path, stack, logged.append)
        results = [asyncio.run(routes._retry_after_exit(*args)) for _ in range(2)]
    finally:
        routes.active_runs.pop("t409", None)
    assert results == [True, False] and len(seen) == 1
    assert seen[0].services[0].run_command == "pnpm run dev" and seen[0].services[0].install_command is None
    assert any("Fix #409" in m for m in logged)


@pytest.mark.parametrize("line", [
    'failed to resolve reference "docker.io/x/y:1": docker.io/x/y:1: not found',
    'failed to copy: httpReadSeeker: failed open: toomanyrequests: You have reached your unauthenticated pull rate limit',
    'Get "https://api.example.com/": context deadline exceeded',
])
def test_permanent_or_unrelated_errors_do_not_match(line):
    assert not has_signature([line])


def test_old_error_far_above_does_not_match():
    assert has_signature(LOG) and not has_signature(LOG + ["ok"] * 60)
