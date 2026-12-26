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
        (dest / ".git" / "objects").mkdir(parents=True, exist_ok=True)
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
        (dest / ".git" / "objects").mkdir(parents=True, exist_ok=True)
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
    (existing / ".git" / "objects").mkdir(parents=True)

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
        (dest / ".git" / "objects").mkdir(parents=True, exist_ok=True)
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
            (dest / ".git" / "objects").mkdir(parents=True, exist_ok=True)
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
# Fix #64: per-destination clone lock
# ---------------------------------------------------------------------------


def _join_all(threads, timeout=10.0):
    for t in threads:
        t.join(timeout=timeout)
        assert not t.is_alive(), "clone thread hung"


def test_fix64_three_threads_same_repo_clone_once_same_path(tmp_path, monkeypatch):
    in_clone = threading.Event()
    release = threading.Event()
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        dest = Path(cmd[-1])
        (dest / "partial.txt").write_text("in-flight", encoding="utf-8")
        in_clone.set()
        release.wait(timeout=5.0)
        (dest / ".git" / "objects").mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    results, errors = [], []

    def worker():
        try:
            results.append(RepoManager(Settings(workspace_dir=tmp_path))._clone_repo("https://github.com/org/tri-repo"))
        except Exception as exc:
            errors.append(exc)

    first = threading.Thread(target=worker)
    first.start()
    assert in_clone.wait(timeout=5.0)
    others = [threading.Thread(target=worker) for _ in range(2)]
    for t in others:
        t.start()
    time.sleep(0.05)
    release.set()
    _join_all([first, *others])

    assert not errors
    assert len(calls) == 1
    assert results == [tmp_path / "tri-repo"] * 3


def test_fix64_different_repos_still_run_in_parallel(tmp_path, monkeypatch):
    barrier = threading.Barrier(2, timeout=5.0)

    def fake_run(cmd, **kwargs):
        barrier.wait()  # both clones must be inside git at the same time
        (Path(cmd[-1]) / ".git" / "objects").mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    results, errors = {}, []

    def worker(name):
        try:
            results[name] = RepoManager(Settings(workspace_dir=tmp_path))._clone_repo(f"https://github.com/org/{name}")
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in ("par-a", "par-b")]
    for t in threads:
        t.start()
    _join_all(threads)

    assert not errors
    assert results == {"par-a": tmp_path / "par-a", "par-b": tmp_path / "par-b"}


def test_fix64_failed_first_clone_releases_lock_and_waiter_retries(tmp_path, monkeypatch):
    in_clone = threading.Event()
    release = threading.Event()
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if len(calls) == 1:
            in_clone.set()
            release.wait(timeout=5.0)
            return SimpleNamespace(returncode=128, stdout="", stderr="fatal: repository not found")
        (Path(cmd[-1]) / ".git" / "objects").mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    results, errors = [], []

    def worker():
        try:
            results.append(RepoManager(Settings(workspace_dir=tmp_path))._clone_repo("https://github.com/org/flaky-repo"))
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=worker)
    t1.start()
    assert in_clone.wait(timeout=5.0)
    t2 = threading.Thread(target=worker)
    t2.start()
    time.sleep(0.05)
    release.set()
    _join_all([t1, t2])

    assert len(errors) == 1 and isinstance(errors[0], RuntimeError)
    assert "Git clone failed" in str(errors[0])
    assert results == [tmp_path / "flaky-repo"]
    # A third call takes the lock immediately and reuses the finished clone
    t3 = threading.Thread(target=worker)
    t3.start()
    _join_all([t3])
    assert len(calls) == 2
    assert results == [tmp_path / "flaky-repo"] * 2


def test_fix64_exception_in_run_releases_lock(tmp_path, monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if len(calls) == 1:
            raise OSError("git exploded")
        (Path(cmd[-1]) / ".git" / "objects").mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    mgr = RepoManager(Settings(workspace_dir=tmp_path))
    with pytest.raises(OSError):
        mgr._clone_repo("https://github.com/org/boom-repo")

    results = []
    t = threading.Thread(target=lambda: results.append(mgr._clone_repo("https://github.com/org/boom-repo")))
    t.start()
    _join_all([t])
    assert results == [tmp_path / "boom-repo"]
    assert len(calls) == 2


def test_fix64_lock_timeout_gives_turkish_error_without_hanging(tmp_path, monkeypatch):
    import backend.services.repo_manager as rm

    def fail_run(*args, **kwargs):
        raise AssertionError("must not clone while another clone holds the lock")

    monkeypatch.setattr(subprocess, "run", fail_run)
    monkeypatch.setattr(rm, "_CLONE_LOCK_TIMEOUT", 0.1)
    lock = rm.clone_lock_for(tmp_path / "busy-repo")
    assert lock.acquire(timeout=1.0)
    try:
        with pytest.raises(RuntimeError, match="Ortamsal: aynı repo için başka bir klonlama sürüyor"):
            RepoManager(Settings(workspace_dir=tmp_path))._clone_repo("https://github.com/org/busy-repo")
    finally:
        lock.release()


def test_fix64_lock_timeout_not_shorter_than_git_timeout():
    import backend.services.repo_manager as rm

    assert rm._CLONE_LOCK_TIMEOUT >= rm._GIT_CLONE_TIMEOUT == 600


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
    assert popen_cmds == [["cmd.exe", "/d", "/c", "start", "", str(desktop)]]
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


def test_fix9_ensure_docker_daemon_does_not_crash_when_docker_binary_missing(monkeypatch):
    logs = []

    def missing_docker(*args, **kwargs):
        raise FileNotFoundError("docker not found")

    monkeypatch.setattr(subprocess, "run", missing_docker)

    assert EnvManager.ensure_docker_daemon(log_cb=logs.append) is False
    assert any("[ERROR]" in line for line in logs)


# ---------------------------------------------------------------------------
# Fix #63: docker CLI yokken ensure_docker_daemon / sidecars._docker çökmez
# ---------------------------------------------------------------------------

DOCKER_MISSING_TR = (
    "[ERROR] Ortamsal: Docker bulunamadı (docker komutu PATH'te yok); Docker Desktop kurulu ve çalışır olmalı."
)


def _missing(*args, **kwargs):
    raise FileNotFoundError(2, "The system cannot find the file specified", "docker")


def test_fix63_docker_cli_missing_returns_false_with_turkish_message(monkeypatch):
    logs = []
    monkeypatch.setattr(subprocess, "run", _missing)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("no Popen")))
    monkeypatch.setattr(time, "sleep", lambda _s: (_ for _ in ()).throw(AssertionError("no sleep")))

    assert EnvManager.ensure_docker_daemon(log_cb=logs.append) is False
    assert logs == [DOCKER_MISSING_TR]
    # log_cb olmadan da çökmez
    assert EnvManager.ensure_docker_daemon() is False


def test_fix63_desktop_start_oserror_returns_false_with_turkish_message(tmp_path, monkeypatch):
    desktop = tmp_path / "Docker" / "Docker" / "Docker Desktop.exe"
    desktop.parent.mkdir(parents=True)
    desktop.write_bytes(b"")
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setattr(os, "name", "nt")
    logs = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=1))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: (_ for _ in ()).throw(OSError(193, "not a valid Win32 app")))

    assert EnvManager.ensure_docker_daemon(log_cb=logs.append) is False
    assert logs[-1] == DOCKER_MISSING_TR


def test_fix63_daemon_running_behaviour_unchanged(monkeypatch):
    calls, logs = [], []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("no Popen")))

    assert EnvManager.ensure_docker_daemon(log_cb=logs.append) is True
    assert calls == [["docker", "info"]]
    assert logs == []


def test_fix63_daemon_down_start_timeout_behaviour_unchanged(tmp_path, monkeypatch):
    desktop = tmp_path / "Docker" / "Docker" / "Docker Desktop.exe"
    desktop.parent.mkdir(parents=True)
    desktop.write_bytes(b"")
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setattr(os, "name", "nt")

    now = [0.0]
    sleeps, popens, logs = [], [], []

    def fake_sleep(secs):
        sleeps.append(secs)
        now[0] += secs

    monkeypatch.setattr(time, "time", lambda: now[0])
    monkeypatch.setattr(time, "sleep", fake_sleep)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=1))
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: popens.append(cmd) or SimpleNamespace(pid=1))

    assert EnvManager.ensure_docker_daemon(log_cb=logs.append, wait_seconds=9) is False
    assert popens == [["cmd.exe", "/d", "/c", "start", "", str(desktop)]]
    assert sleeps == [3, 3, 3]
    assert logs == [
        "[DOCKER] Engine not running; starting Docker Desktop...",
        "[ERROR] Docker engine did not start within 9s.",
    ]
    assert DOCKER_MISSING_TR not in logs


def test_fix63_sidecars_docker_helper_does_not_crash_when_cli_missing(monkeypatch):
    from backend.services import sidecars

    monkeypatch.setattr(sidecars.subprocess, "run", _missing)
    res = sidecars._docker(["rm", "-f", "rr-pod"])
    assert res.returncode == 127
    assert "Docker bulunamadı" in res.stderr
    assert res.args == ["docker", "rm", "-f", "rr-pod"]


def test_fix63_run_api_docker_missing_ends_failed_with_turkish_error(client, tmp_path, monkeypatch,
                                                                    fake_runner, pipeline_done):
    """/api/run: docker gerektiren çalıştırma, docker CLI yokken 500 vermez; çalıştırma FAILED ve Türkçe hata."""
    import backend.services.env_manager as env_mod
    from backend.api import routes

    # fake_env'in sahte ensure_docker_daemon'u yerine gerçek kod; yalnız subprocess sahte (docker yok)
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", EnvManager.ensure_docker_daemon)
    monkeypatch.setattr(env_mod, "subprocess", SimpleNamespace(run=_missing, Popen=_missing,
                                                               PIPE=-1, STDOUT=-2, DEVNULL=-3))
    repo = _fastapi_repo(tmp_path)
    res = client.post("/api/run", json={
        "local_path": str(repo), "port": 8791,
        "custom_install_command": "",
        "custom_run_command": "docker run --rm -p 8791:8000 example/app",
    })
    assert res.status_code == 200
    run_id = res.json()["run_id"]
    pipeline_done(run_id)

    status = client.get(f"/api/status/{run_id}")
    assert status.status_code == 200
    data = status.json()
    assert data["status"] == "failed"
    assert DOCKER_MISSING_TR in data["logs"]
    assert fake_runner.started == []


# /api/run testi için test_routes_pipeline fikstürleri (sahte süreç, docker, meta, saat; ağ yok)
from tests.test_routes_pipeline import (  # noqa: E402,F401
    _fastapi_repo,
    client,
    fake_clock,
    fake_env,
    fake_meta,
    fake_runner,
    no_real_spawn,
    pipeline_done,
    quiet_detector,
    registry,
)
