"""Fix #644: Docker motoru kapsayici beklenirken koptuysa ayni komut bir kez; imza yoksa davranis ayni (ağsız)."""
import asyncio

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services.docker_pull_retry import has_signature, plan_retry

# project-real-estate-laravel-php-filament 4dde2e7.log:1566-1568 (yalniz zaman damgasi ve sozcuk bicimi korundu)
LOG = [
    "  - Syncing liberusoftware/module-manager (1.10.5) into cache",
    'time="2026-12-23T20:40:26+03:00" level=error msg="error waiting for container: unexpected EOF"',
    "[ERROR] Application process exited unexpectedly (Exit code: 125).",
]
# Fix #409 bicimi (shipkeep 380951c.log:302) bu degisiklikten sonra da eslesmeli
PULL = ['failed to copy: httpReadSeeker: failed open: failed to do request: Get "https://production.cloudfront.docker.com/'
        'x": context deadline exceeded']


def test_engine_loss_retries_same_command_once(tmp_path, monkeypatch):
    seen, logged = [], []

    async def fake_exec(run_id, req):
        seen.append(req)

    monkeypatch.setattr(routes, "_execute_pipeline", fake_exec)
    stack = type("S", (), {"framework": "php_docker", "install_command": None,
                           "run_command": "docker run --rm -p 8308:8308 app"})()
    routes.active_runs["t644"] = {"status": StatusEnum.RUNNING, "logs": list(LOG), "port": 8308}
    try:
        args = ("t644", RunRequest(repo_url="https://example.invalid/o/r", port=8308), tmp_path, tmp_path, stack, logged.append)
        results = [asyncio.run(routes._retry_after_exit(*args)) for _ in range(2)]
    finally:
        routes.active_runs.pop("t644", None)
    assert results == [True, False] and len(seen) == 1
    assert seen[0].services[0].run_command == "docker run --rm -p 8308:8308 app"
    assert seen[0].services[0].install_command is None and any("#644" in m for m in logged)


def test_signature_matches_only_the_engine_line_in_the_tail():
    assert has_signature(LOG) and not has_signature(LOG + ["ok"] * 60)


def test_no_signature_keeps_behaviour_identical():
    plain = ["npm run dev", "Error: listen EADDRINUSE :::8308", "[ERROR] Application process exited unexpectedly (Exit code: 1)."]
    assert not has_signature(plain) and plan_retry({}, plain, {"run_command": "x"}) is None
    run = {}
    assert plan_retry(run, LOG, {"run_command": "x", "framework": "php_docker"})["install_command"] is None
    assert run == {"docker_pull_retry": True}


def test_fix409_pull_form_and_permanent_errors_are_unchanged():
    assert has_signature(PULL)
    assert not has_signature(['failed to copy: httpReadSeeker: toomanyrequests: rate limit'])
    assert not has_signature(['Get "https://api.example.com/": context deadline exceeded'])


def test_fix614_pod_lost_before_the_app_joined_is_the_same_engine_loss():
    # manyfold3d/manyfold 4dde2e7.log:958-970 (motor yeniden acildi, pod kayboldu)
    lines = ["docker: Error response from daemon: joining network namespace of container: No such container: rr_pod_manyfold",
             "[ERROR] Application process exited unexpectedly (Exit code: 125)."]
    assert has_signature(lines)
    assert not has_signature(["docker: Error response from daemon: joining network namespace of container: No such container: other"])
