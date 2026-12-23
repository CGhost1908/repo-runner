"""Fix #304: the retry's old-attempt cleanup must not remove the freshly started sidecar pod."""
import asyncio
import subprocess
from pathlib import Path

from backend.api import routes
from backend.services import sidecars
from backend.services.process_runner import ProcessRunner


class FakeDocker:
    """Records containers; `rm -f <name>` removes them, `run -d --name <n>` adds them."""

    def __init__(self) -> None:
        self.alive: set[str] = set()

    def run(self, args, **_kw):
        if args[:2] == ["rm", "-f"] or (args and args[0] == "rm"):
            self.alive.discard(args[-1])
        elif args and args[0] == "run" and "--name" in args:
            self.alive.add(args[args.index("--name") + 1])
        return subprocess.CompletedProcess(["docker", *args], 0, "", "")


class _Proc:
    pid = 0


def _wire(monkeypatch, runner: ProcessRunner, fake: FakeDocker):
    monkeypatch.setattr(routes, "process_runner", runner)
    monkeypatch.setattr(sidecars, "_docker", lambda args, timeout=0: fake.run(args))
    monkeypatch.setattr(sidecars, "_wait_in_pod", lambda *a, **k: True)
    monkeypatch.setattr(sidecars, "infra_services", lambda _d: [{
        "name": "db", "image": "mysql:5.7", "command": [], "env": [], "ports": [(3306, 3306)]}])
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda _log: True)

    def fake_subprocess_run(cmd, *a, **k):  # docker rm -f from ProcessRunner._remove_container; taskkill must not run
        if cmd and cmd[0] == "docker":
            fake.run(cmd[1:])
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr("backend.services.process_runner.subprocess.run", fake_subprocess_run)


def test_retry_keeps_new_pod_after_previous_attempt_cleanup(monkeypatch, tmp_path):
    repo = tmp_path / "eagle"
    repo.mkdir()
    fake, runner = FakeDocker(), ProcessRunner()
    _wire(monkeypatch, runner, fake)
    pod = sidecars.pod_name(repo)
    cmd = ["docker", "run", "--rm", "--name", "rr_eagle_8301", "-p", "8301:8080", "img", "sh", "-c", "x"]

    asyncio.run(routes._start_sidecars_if_needed(cmd, "run1", repo, repo, lambda _m: None))  # first attempt
    runner._processes["run1"] = _Proc()  # the exited first attempt is still registered
    assert pod in fake.alive

    asyncio.run(routes._start_sidecars_if_needed(cmd, "run1", repo, repo, lambda _m: None))  # retry
    # what process_runner.start() would have done right after the sidecars
    if "run1" in runner._processes:
        runner.stop("run1")
    assert pod in fake.alive, "retry pod was removed by the previous attempt's cleanup"
    assert pod in runner._containers.get("run1", [])


def test_first_attempt_has_nothing_to_release(monkeypatch, tmp_path):
    repo = tmp_path / "plain"
    repo.mkdir()
    fake, runner = FakeDocker(), ProcessRunner()
    _wire(monkeypatch, runner, fake)
    assert runner.release_previous("never-started") is False
    asyncio.run(routes._start_sidecars_if_needed(["docker", "run", "--name", "a", "i"], "r", repo, repo, lambda _m: None))
    assert sidecars.pod_name(repo) in fake.alive


def test_project_without_pod_does_not_touch_previous_process(monkeypatch, tmp_path):
    repo = tmp_path / "nopod"
    repo.mkdir()
    fake, runner = FakeDocker(), ProcessRunner()
    _wire(monkeypatch, runner, fake)
    monkeypatch.setattr(sidecars, "infra_services", lambda _d: [])
    runner._processes["r"] = _Proc()
    out = asyncio.run(routes._start_sidecars_if_needed(["python", "app.py"], "r", repo, repo, lambda _m: None))
    assert out == ["python", "app.py"]
    assert "r" in runner._processes  # untouched: process_runner.start() stops it as before
