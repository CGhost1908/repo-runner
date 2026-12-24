"""Fix #284: Fix #283'un (plan_go_runtime_retry) routes.py hata yoluna baglanmasi; imzali gunlukte tek retry, imzasizda yok."""
import asyncio
import inspect

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import polyglot

CMD = "docker run --rm -p 8080:8080 golang:1 sh -c 'go run .'"
SIG = "../mod/sonic@v1.14.1/x.go:12:3: undefined: GoMapIterator"


@pytest.fixture
def harness(tmp_path, monkeypatch):
    (tmp_path / "go.mod").write_text("module x\n\ngo 1.22\n", encoding="utf-8")
    monkeypatch.setattr(polyglot, "docker_manifest_exists", lambda image: True)
    seen = []

    async def fake_exec(run_id, req):
        seen.append(req)

    monkeypatch.setattr(routes, "_execute_pipeline", fake_exec)
    stack = type("S", (), {"framework": "go_docker", "install_command": None, "run_command": CMD})()
    req = RunRequest(repo_url="https://example.invalid/o/r", port=8080)
    logged = []

    def go(logs):
        routes.active_runs["t284"] = {"status": StatusEnum.RUNNING, "logs": list(logs), "port": 8080}
        try:
            first = asyncio.run(routes._try_go_runtime_retry("t284", req, tmp_path, tmp_path, stack, logged.append))
            second = asyncio.run(routes._try_go_runtime_retry("t284", req, tmp_path, tmp_path, stack, logged.append))
            return first, second
        finally:
            routes.active_runs.pop("t284", None)

    return go, seen, logged


def test_signature_log_retries_once_on_gomod_image(harness):
    go, seen, logged = harness
    first, second = go(["building", SIG])
    assert first is True and second is False and len(seen) == 1
    svc = seen[0].services[0]
    assert svc.run_command.startswith("docker run") and "golang:1.22 sh" in svc.run_command and "golang:1 " not in svc.run_command
    assert svc.framework == "go_docker" and svc.port == 8080
    assert any("[RETRY]" in m and "(Fix #283)" in m for m in logged)


def test_no_signature_means_no_retry_and_no_log(harness):
    go, seen, logged = harness
    first, second = go(["main.go:5: undefined: foo", "build failed"])
    assert (first, second) == (False, False) and seen == [] and logged == []


def test_non_container_framework_untouched(harness, tmp_path):
    go, seen, logged = harness
    stack = type("S", (), {"framework": "go", "install_command": None, "run_command": CMD})()
    routes.active_runs["t284b"] = {"status": StatusEnum.RUNNING, "logs": [SIG], "port": 8080}
    try:
        req = RunRequest(repo_url="https://example.invalid/o/r", port=8080)
        assert asyncio.run(routes._try_go_runtime_retry("t284b", req, tmp_path, tmp_path, stack, logged.append)) is False
    finally:
        routes.active_runs.pop("t284b", None)
    assert seen == []


def test_failure_path_calls_the_go_retry_next_to_hugo():
    assert "_retry_after_exit(" in inspect.getsource(routes._execute_pipeline)
    src = inspect.getsource(routes._retry_after_exit)  # Fix #408: zincir tek islevde, iki yoldan cagrilir
    assert src.index("_try_hugo_version_retry,") < src.index("_try_go_runtime_retry,") < src.index("_try_log_dir_retry,")
