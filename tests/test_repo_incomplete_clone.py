"""Fix #101: mark incomplete git clones and refuse to reuse them on retry."""
import os
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import backend.services.repo_manager as rm
from backend.config import Settings
from backend.services.repo_manager import (
    DISK_FULL_MESSAGE,
    INCOMPLETE_CLONE_MARKER,
    RepoManager,
    _is_usable_clone,
)

MB = 1024 * 1024


@pytest.fixture
def plenty_of_disk(monkeypatch):
    monkeypatch.delenv("REPO_RUNNER_MIN_FREE_MB", raising=False)
    monkeypatch.setattr(
        rm.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=1000 * MB, used=100 * MB, free=900 * MB),
    )


def test_fix101_is_usable_clone_unit(tmp_path):
    missing_git = tmp_path / "no-git"
    missing_git.mkdir()
    assert _is_usable_clone(missing_git) is False

    incomplete = tmp_path / "incomplete"
    (incomplete / ".git" / "objects").mkdir(parents=True)
    (incomplete / INCOMPLETE_CLONE_MARKER).write_bytes(b"")
    assert _is_usable_clone(incomplete) is False

    usable = tmp_path / "usable"
    (usable / ".git" / "objects").mkdir(parents=True)
    assert _is_usable_clone(usable) is True


def test_fix101_is_usable_clone_marker_without_git_is_false(tmp_path):
    only_marker = tmp_path / "only-marker"
    only_marker.mkdir()
    (only_marker / INCOMPLETE_CLONE_MARKER).write_bytes(b"")
    assert _is_usable_clone(only_marker) is False


def test_fix101_checkout_failed_writes_marker_and_raises_disk_full(tmp_path, monkeypatch, plenty_of_disk):
    stderr = (
        "Cloning into 'uno'...\n"
        "error: unable to write file src/Foo.cs\n"
        "fatal: unable to checkout working tree\n"
        "warning: Clone succeeded, but checkout failed.\n"
        "and retry with 'git restore --source=HEAD :/'\n"
    )

    def fake_run(cmd, **kwargs):
        dest = Path(cmd[-1])
        (dest / ".git" / "objects").mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(returncode=128, stdout="", stderr=stderr)

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(RuntimeError) as ei:
        RepoManager(Settings(workspace_dir=tmp_path))._clone_repo("https://github.com/org/uno")

    assert str(ei.value).startswith(DISK_FULL_MESSAGE)
    marker = tmp_path / "uno" / INCOMPLETE_CLONE_MARKER
    assert marker.exists()
    assert marker.read_bytes() == b""


def test_fix101_next_call_cleans_incomplete_clone_and_reclones(tmp_path, monkeypatch, plenty_of_disk):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        dest = Path(cmd[-1])
        if len(calls) == 1:
            (dest / ".git" / "objects").mkdir(parents=True, exist_ok=True)
            (dest / "partial.txt").write_text("half", encoding="utf-8")
            return SimpleNamespace(
                returncode=128,
                stdout="",
                stderr="error: unable to write file x\nand retry with 'git restore --source=HEAD :/'",
            )
        assert not (dest / INCOMPLETE_CLONE_MARKER).exists()
        assert not (dest / "partial.txt").exists()
        (dest / ".git" / "objects").mkdir(parents=True, exist_ok=True)
        (dest / "README.md").write_text("ok", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    mgr = RepoManager(Settings(workspace_dir=tmp_path))

    with pytest.raises(RuntimeError):
        mgr._clone_repo("https://github.com/org/retry-repo")

    assert (tmp_path / "retry-repo" / ".git").is_dir()
    assert (tmp_path / "retry-repo" / INCOMPLETE_CLONE_MARKER).exists()

    target = mgr._clone_repo("https://github.com/org/retry-repo")
    assert target == tmp_path / "retry-repo"
    assert len(calls) == 2
    assert not (target / INCOMPLETE_CLONE_MARKER).exists()
    assert (target / "README.md").exists()


def test_fix101_timeout_leaving_git_marks_incomplete_and_next_call_reclones(tmp_path, monkeypatch, plenty_of_disk):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        dest = Path(cmd[-1])
        if len(calls) == 1:
            (dest / ".git" / "objects").mkdir(parents=True, exist_ok=True)
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=600)
        (dest / ".git" / "objects").mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    mgr = RepoManager(Settings(workspace_dir=tmp_path))

    with pytest.raises(RuntimeError, match="timed out"):
        mgr._clone_repo("https://github.com/org/slow-repo")

    assert (tmp_path / "slow-repo" / ".git").is_dir()
    assert (tmp_path / "slow-repo" / INCOMPLETE_CLONE_MARKER).exists()

    target = mgr._clone_repo("https://github.com/org/slow-repo")
    assert target == tmp_path / "slow-repo"
    assert len(calls) == 2
    assert not (target / INCOMPLETE_CLONE_MARKER).exists()


def test_fix101_readonly_git_files_in_incomplete_clone_cleaned_without_cmd_c(tmp_path, monkeypatch, plenty_of_disk):
    target_dir = tmp_path / "ro-repo"
    pack_dir = target_dir / ".git" / "objects" / "pack"
    pack_dir.mkdir(parents=True)
    ro_file = pack_dir / "pack-123.idx"
    ro_file.write_bytes(b"idx")
    os.chmod(ro_file, stat.S_IREAD)
    (target_dir / INCOMPLETE_CLONE_MARKER).write_bytes(b"")

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        assert cmd[0] == "git" and cmd[1] == "clone"
        dest = Path(cmd[-1])
        assert not (dest / ".git" / "objects" / "pack" / "pack-123.idx").exists()
        (dest / ".git" / "objects").mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    target = RepoManager(Settings(workspace_dir=tmp_path))._clone_repo("https://github.com/org/ro-repo")

    assert target == target_dir
    assert len(calls) == 1
    assert not any("cmd" in str(c[0]).lower() for c in calls)
    assert not (target / INCOMPLETE_CLONE_MARKER).exists()


def test_fix101_usable_git_repo_without_marker_is_reused(tmp_path, monkeypatch, plenty_of_disk):
    ready = tmp_path / "ready-repo"
    (ready / ".git" / "objects").mkdir(parents=True)

    def fail_run(*args, **kwargs):
        raise AssertionError("subprocess.run must not be called for a complete clone")

    monkeypatch.setattr(subprocess, "run", fail_run)
    target = RepoManager(Settings(workspace_dir=tmp_path))._clone_repo("https://github.com/org/ready-repo")
    assert target == ready


def test_fix101_incomplete_candidate_skipped_when_scanning_workspace(tmp_path, monkeypatch, plenty_of_disk):
    # A disambiguated or previously named incomplete dir must not be returned as a candidate
    incomplete = tmp_path / "other_demo"
    (incomplete / ".git" / "objects").mkdir(parents=True)
    (incomplete / INCOMPLETE_CLONE_MARKER).write_bytes(b"")

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        (Path(cmd[-1]) / ".git" / "objects").mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    target = RepoManager(Settings(workspace_dir=tmp_path))._clone_repo("https://github.com/org/demo")
    assert target == tmp_path / "demo"
    assert len(calls) == 1
