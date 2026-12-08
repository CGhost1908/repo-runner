import os
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.config import Settings
from backend.services.env_manager import EnvManager
from backend.services.project_meta import META_FILENAME, ProjectMetaManager
from backend.services.repo_manager import RepoManager


# ---------------------------------------------------------------------------
# Fix #3 & Fix #13: Parallel cloning race protection & leftover cleanup
# ---------------------------------------------------------------------------


def test_fix3_clone_skips_in_flight_dir_without_git_and_does_not_write_meta(tmp_path, monkeypatch):
    in_flight = tmp_path / "in-flight-repo"
    in_flight.mkdir()

    def fake_run(cmd, **kwargs):
        dest = Path(cmd[-1])
        (dest / ".git").mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    mgr = RepoManager(Settings(workspace_dir=tmp_path))
    target = mgr._clone_repo("https://github.com/org/other-repo")

    assert target == tmp_path / "other-repo"
    assert (target / ".git").is_dir()
    assert list(in_flight.iterdir()) == []


def test_fix13_find_cached_recipe_does_not_pollute_empty_in_flight_dir(tmp_path):
    in_flight = tmp_path / "in-flight-repo"
    in_flight.mkdir()

    assert ProjectMetaManager.find_cached_recipe("https://github.com/org/in-flight-repo", tmp_path) is None
    assert ProjectMetaManager.find_cached_recipe("https://github.com/org/other-repo", tmp_path) is None
    assert not (in_flight / META_FILENAME).exists()
    assert list(in_flight.iterdir()) == []


def test_fix3_leftover_stray_meta_dir_is_reset_before_clone(tmp_path, monkeypatch):
    leftover = tmp_path / "broken-repo"
    leftover.mkdir()
    (leftover / META_FILENAME).write_text('{"repo_name": "broken-repo", "repo_owner": "org"}', encoding="utf-8")

    clone_calls = []

    def fake_run(cmd, **kwargs):
        clone_calls.append(cmd)
        dest = Path(cmd[-1])
        assert not (dest / META_FILENAME).exists()
        (dest / ".git").mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    mgr = RepoManager(Settings(workspace_dir=tmp_path))
    target = mgr._clone_repo("https://github.com/org/broken-repo")

    assert len(clone_calls) == 1
    assert target == leftover
    meta = ProjectMetaManager.get_meta(target)
    assert meta["repo_owner"] == "org"
    assert meta["repo_url"] == "https://github.com/org/broken-repo"


def test_fix3_existing_git_repo_is_reused_without_reclone(tmp_path, monkeypatch):
    existing = tmp_path / "ready-repo"
    (existing / ".git").mkdir(parents=True)

    def fail_run(*args, **kwargs):
        raise AssertionError("subprocess.run should not be called when .git already exists")

    monkeypatch.setattr(subprocess, "run", fail_run)

    mgr = RepoManager(Settings(workspace_dir=tmp_path))
    target = mgr._clone_repo("https://github.com/org/ready-repo")

    assert target == existing


def test_fix3_different_repos_clone_concurrently_without_blocking_each_other(tmp_path, monkeypatch):
    alpha_started = threading.Event()
    beta_finished = threading.Event()
    errors = []
    results = {}

    def fake_run(cmd, **kwargs):
        dest = Path(cmd[-1])
        if dest.name == "repo-alpha":
            alpha_started.set()
            # Wait for repo-beta to finish while repo-alpha is still in-flight
            assert beta_finished.wait(timeout=2.0), "repo-beta was blocked by repo-alpha"
        (dest / ".git").mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    def worker(name: str, done_event: threading.Event | None = None):
        try:
            mgr = RepoManager(Settings(workspace_dir=tmp_path))
            results[name] = mgr._clone_repo(f"https://github.com/org/{name}")
        except Exception as exc:
            errors.append(exc)
        finally:
            if done_event is not None:
                done_event.set()

    t1 = threading.Thread(target=worker, args=("repo-alpha",))
    t1.start()
    assert alpha_started.wait(timeout=2.0)

    t2 = threading.Thread(target=worker, args=("repo-beta", beta_finished))
    t2.start()
    t2.join(timeout=3.0)
    t1.join(timeout=3.0)

    assert not errors
    assert results["repo-alpha"] == tmp_path / "repo-alpha"
    assert results["repo-beta"] == tmp_path / "repo-beta"


@pytest.mark.xfail(
    strict=True,
    reason="RepoManager._clone_repo lacks a per-repo lock or atomic staging for concurrent clones of the same repo",
)
def test_fix3_concurrent_same_repo_clones_do_not_collide(tmp_path, monkeypatch):
    clone_started = threading.Event()
    allow_finish = threading.Event()
    clone_count = 0
    count_lock = threading.Lock()
    results = []
    errors = []

    def fake_run(cmd, **kwargs):
        nonlocal clone_count
        dest = Path(cmd[-1])
        with count_lock:
            clone_count += 1
            call_num = clone_count
        if call_num == 1:
            # Simulate git clone having started writing files before .git is finalized
            (dest / "partial.txt").write_text("in-flight", encoding="utf-8")
            clone_started.set()
            allow_finish.wait(timeout=2.0)
            (dest / ".git").mkdir(parents=True, exist_ok=True)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(
            returncode=128,
            stdout="",
            stderr="fatal: destination path already exists and is not an empty directory.",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)

    def worker():
        try:
            mgr = RepoManager(Settings(workspace_dir=tmp_path))
            results.append(mgr._clone_repo("https://github.com/org/same-repo"))
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=worker)
    t1.start()
    assert clone_started.wait(timeout=2.0)

    t2 = threading.Thread(target=worker)
    t2.start()
    time.sleep(0.05)
    allow_finish.set()

    t1.join(timeout=3.0)
    t2.join(timeout=3.0)

    assert not errors
    assert clone_count == 1
    assert len(results) == 2


# ---------------------------------------------------------------------------
# Fix #9: EnvManager.ensure_docker_daemon
# ---------------------------------------------------------------------------


def test_fix9_ensure_docker_daemon_returns_true_immediately_when_already_running(monkeypatch):
    popen_called = False
    sleep_called = False

    def fake_run(cmd, **kwargs):
        assert cmd == ["docker", "info"]
        return SimpleNamespace(returncode=0)

    def fake_popen(*args, **kwargs):
        nonlocal popen_called
        popen_called = True
        raise AssertionError("Docker Desktop should not be launched when daemon is up")

    def fake_sleep(_secs):
        nonlocal sleep_called
        sleep_called = True

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(time, "sleep", fake_sleep)

    assert EnvManager.ensure_docker_daemon() is True
    assert not popen_called
    assert not sleep_called


def test_fix9_ensure_docker_daemon_starts_desktop_and_returns_true_when_ready(tmp_path, monkeypatch):
    desktop = tmp_path / "Docker" / "Docker" / "Docker Desktop.exe"
    desktop.parent.mkdir(parents=True)
    desktop.write_bytes(b"")

    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setattr(os, "name", "nt")

    info_calls = 0
    popen_cmds = []
    logs = []

    def fake_run(cmd, **kwargs):
        nonlocal info_calls
        info_calls += 1
        return SimpleNamespace(returncode=0 if info_calls >= 2 else 1)

    def fake_popen(cmd, **kwargs):
        popen_cmds.append(cmd)
        return SimpleNamespace(pid=12345)

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(time, "sleep", lambda _s: None)

    assert EnvManager.ensure_docker_daemon(log_cb=logs.append, wait_seconds=10) is True
    assert popen_cmds == [[str(desktop)]]
    assert any("starting Docker Desktop" in line for line in logs)
    assert any("Engine is up" in line for line in logs)


def test_fix9_ensure_docker_daemon_times_out_safely_without_hanging(tmp_path, monkeypatch):
    desktop = tmp_path / "Docker" / "Docker" / "Docker Desktop.exe"
    desktop.parent.mkdir(parents=True)
    desktop.write_bytes(b"")

    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setattr(os, "name", "nt")

    now = [1000.0]
    logs = []

    def fake_time():
        return now[0]

    def fake_sleep(secs):
        now[0] += secs

    monkeypatch.setattr(time, "time", fake_time)
    monkeypatch.setattr(time, "sleep", fake_sleep)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=1))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: SimpleNamespace(pid=12345))

    assert EnvManager.ensure_docker_daemon(log_cb=logs.append, wait_seconds=5) is False
    assert any("did not start within 5s" in line for line in logs)


def test_fix9_ensure_docker_daemon_returns_false_when_desktop_exe_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setattr(os, "name", "nt")

    popen_called = False
    logs = []

    def fake_popen(*args, **kwargs):
        nonlocal popen_called
        popen_called = True

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=1))
    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    assert EnvManager.ensure_docker_daemon(log_cb=logs.append) is False
    assert not popen_called
    assert any("[ERROR]" in line for line in logs)


def test_fix9_ensure_docker_daemon_returns_false_on_non_windows_when_down(monkeypatch):
    import backend.services.env_manager as env_mod

    monkeypatch.setattr(env_mod, "os", SimpleNamespace(name="posix", environ=os.environ))
    logs = []

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=1))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("no Popen on posix")))

    assert EnvManager.ensure_docker_daemon(log_cb=logs.append) is False
    assert any("[ERROR]" in line for line in logs)


@pytest.mark.xfail(
    strict=True,
    reason="EnvManager.ensure_docker_daemon does not catch FileNotFoundError when docker CLI is missing",
)
def test_fix9_ensure_docker_daemon_does_not_crash_when_docker_binary_missing(monkeypatch):
    logs = []

    def missing_docker(*args, **kwargs):
        raise FileNotFoundError("docker not found")

    monkeypatch.setattr(subprocess, "run", missing_docker)

    assert EnvManager.ensure_docker_daemon(log_cb=logs.append) is False
    assert any("[ERROR]" in line for line in logs)
