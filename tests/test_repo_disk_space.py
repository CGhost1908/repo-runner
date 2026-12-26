"""Fix #83: disk-full clone errors -> Turkish environmental message + free-space pre-check."""
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import backend.services.repo_manager as rm
from backend.config import Settings
from backend.services.repo_manager import DISK_FULL_MESSAGE, RepoManager, classify_disk_error

MB = 1024 * 1024
DISK_PREFIX = "Ortamsal: disk alanı yetersiz"


def _usage(free_mb):
    def fake(path):
        return SimpleNamespace(total=1000 * MB, used=1000 * MB - free_mb * MB, free=free_mb * MB)
    return fake


@pytest.fixture
def plenty_of_disk(monkeypatch):
    monkeypatch.delenv("REPO_RUNNER_MIN_FREE_MB", raising=False)
    monkeypatch.setattr(rm.shutil, "disk_usage", _usage(10_000))


def _failing_run(stderr, calls=None):
    def fake_run(cmd, **kwargs):
        if calls is not None:
            calls.append(cmd)
        return SimpleNamespace(returncode=128, stdout="", stderr=stderr)
    return fake_run


def _ok_run(calls):
    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        (Path(cmd[-1]) / ".git" / "objects").mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    return fake_run


def _join_all(threads, timeout=10.0):
    for t in threads:
        t.join(timeout=timeout)
        assert not t.is_alive(), "clone thread hung"


def test_fix83_no_space_left_on_device_gives_turkish_message(tmp_path, monkeypatch, plenty_of_disk):
    monkeypatch.setattr(subprocess, "run", _failing_run(
        "Cloning into 'x'...\nfatal: write error: No space left on device\nfatal: fetch-pack: invalid index-pack output"))
    with pytest.raises(RuntimeError) as ei:
        RepoManager(Settings(workspace_dir=tmp_path))._clone_repo("https://github.com/org/full-repo")
    msg = str(ei.value)
    assert msg.startswith(DISK_PREFIX)
    assert "Git clone failed" not in msg
    assert "No space left on device" in msg


def test_fix83_git_unable_to_write_restore_hint_gives_turkish_message(tmp_path, monkeypatch, plenty_of_disk):
    stderr = (
        "Cloning into 'uno'...\n"
        "error: unable to write file src/Uno.UI/Foo.cs\n"
        "fatal: unable to checkout working tree\n"
        "warning: Clone succeeded, but checkout failed.\n"
        "You can inspect what was checked out with 'git status'\n"
        "and retry with 'git restore --source=HEAD :/'\n"
    )
    monkeypatch.setattr(subprocess, "run", _failing_run(stderr))
    with pytest.raises(RuntimeError, match=DISK_PREFIX) as ei:
        RepoManager(Settings(workspace_dir=tmp_path))._clone_repo("https://github.com/org/uno")
    assert "unable to write file" in str(ei.value)


def test_fix83_windows_not_enough_space_gives_turkish_message(tmp_path, monkeypatch, plenty_of_disk):
    monkeypatch.setattr(subprocess, "run", _failing_run(
        "error: There is not enough space on the disk.\nfatal: cannot create directory"))
    with pytest.raises(RuntimeError, match=DISK_PREFIX):
        RepoManager(Settings(workspace_dir=tmp_path))._clone_repo("https://github.com/org/win-repo")


def test_fix83_repository_not_found_keeps_git_clone_failed(tmp_path, monkeypatch, plenty_of_disk):
    monkeypatch.setattr(subprocess, "run", _failing_run("remote: Repository not found.\nfatal: repository not found"))
    with pytest.raises(RuntimeError) as ei:
        RepoManager(Settings(workspace_dir=tmp_path))._clone_repo("https://github.com/org/missing-repo")
    msg = str(ei.value)
    assert msg.startswith("Git clone failed:")
    assert DISK_PREFIX not in msg


def test_fix83_classifier_is_case_insensitive_and_strict():
    assert classify_disk_error("FATAL: NO SPACE LEFT ON DEVICE") == DISK_FULL_MESSAGE
    assert classify_disk_error("error: ENOSPC while writing") == DISK_FULL_MESSAGE
    assert classify_disk_error("Disk Full") == DISK_FULL_MESSAGE
    # git restore hint alone (no write failure) is not a disk error
    assert classify_disk_error("and retry with 'git restore --source=HEAD :/'") is None
    # write error alone (without the hint) is not enough either
    assert classify_disk_error("error: unable to write sha1 file") is None
    assert classify_disk_error("") is None
    assert classify_disk_error("fatal: Authentication failed") is None


def test_fix83_low_free_space_skips_clone_and_reports_mb(tmp_path, monkeypatch):
    monkeypatch.delenv("REPO_RUNNER_MIN_FREE_MB", raising=False)
    monkeypatch.setattr(rm.shutil, "disk_usage", _usage(100))

    def fail_run(*args, **kwargs):
        raise AssertionError("git clone must not start when the disk is nearly full")

    monkeypatch.setattr(subprocess, "run", fail_run)
    with pytest.raises(RuntimeError) as ei:
        RepoManager(Settings(workspace_dir=tmp_path))._clone_repo("https://github.com/org/low-disk")
    msg = str(ei.value)
    assert msg.startswith(DISK_PREFIX)
    assert "100 MB boş" in msg and "300 MB" in msg


def test_fix83_lower_env_threshold_lets_clone_run(tmp_path, monkeypatch):
    monkeypatch.setenv("REPO_RUNNER_MIN_FREE_MB", "50")
    monkeypatch.setattr(rm.shutil, "disk_usage", _usage(100))
    calls = []
    monkeypatch.setattr(subprocess, "run", _ok_run(calls))
    target = RepoManager(Settings(workspace_dir=tmp_path))._clone_repo("https://github.com/org/env-repo")
    assert len(calls) == 1
    assert target == tmp_path / "env-repo"


def test_fix83_disk_usage_oserror_skips_check(tmp_path, monkeypatch):
    monkeypatch.delenv("REPO_RUNNER_MIN_FREE_MB", raising=False)

    def broken_usage(path):
        raise OSError("cannot stat drive")

    monkeypatch.setattr(rm.shutil, "disk_usage", broken_usage)
    calls = []
    monkeypatch.setattr(subprocess, "run", _ok_run(calls))
    target = RepoManager(Settings(workspace_dir=tmp_path))._clone_repo("https://github.com/org/oserr-repo")
    assert len(calls) == 1
    assert (target / ".git").is_dir()


def test_fix83_default_threshold_is_300_mb(monkeypatch):
    monkeypatch.delenv("REPO_RUNNER_MIN_FREE_MB", raising=False)
    assert rm._env_min_free_mb() == 300
    monkeypatch.setenv("REPO_RUNNER_MIN_FREE_MB", "not-a-number")
    assert rm._env_min_free_mb() == 300


def test_fix83_after_disk_failure_next_call_reclones_and_lock_is_released(tmp_path, monkeypatch, plenty_of_disk):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if len(calls) == 1:
            # git removed its junk on failure: destination keeps no .git
            return SimpleNamespace(returncode=128, stdout="", stderr="fatal: write error: No space left on device")
        (Path(cmd[-1]) / ".git" / "objects").mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    url = "https://github.com/org/half-repo"
    results, errors = [], []

    def worker():
        try:
            results.append(RepoManager(Settings(workspace_dir=tmp_path))._clone_repo(url))
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=worker)
    t1.start()
    _join_all([t1])
    assert len(errors) == 1 and str(errors[0]).startswith(DISK_PREFIX)
    assert not (tmp_path / "half-repo" / ".git").exists()

    # Second call must not treat the failed folder as a valid clone: it runs git again
    t2 = threading.Thread(target=worker)
    t2.start()
    _join_all([t2])
    assert len(calls) == 2
    assert results == [tmp_path / "half-repo"]

    # Third call: lock free, no hang, reuses the finished clone without re-cloning
    t3 = threading.Thread(target=worker)
    t3.start()
    _join_all([t3])
    assert len(calls) == 2
    assert results == [tmp_path / "half-repo"] * 2
    assert rm.clone_lock_for(tmp_path / "half-repo").acquire(timeout=1.0)
    rm.clone_lock_for(tmp_path / "half-repo").release()
