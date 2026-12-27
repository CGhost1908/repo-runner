"""Fix #194: NTFS-invalid file names ("Clone succeeded, but checkout failed") are recovered with valid paths."""
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import backend.services.repo_manager as rm
from backend.config import Settings
from backend.services.repo_manager import RepoManager, is_ntfs_valid_path

MB = 1024 * 1024
NTFS_ERR = ("Cloning into 'x'...\nerror: invalid path '.jvmopts '\n"
            "fatal: unable to checkout working tree\nwarning: Clone succeeded, but checkout failed.")


@pytest.mark.parametrize("path,ok", [
    (".jvmopts ", False), ("a/b.txt.", False), ("dir /f.txt", False), ("a<b>.md", False), ("x*y.rs", False),
    ('q"r', False), ("p|q", False), ("a?b", False), ("a:b", False), ("nul.txt", False), ("src/con", False),
    ("", False), ("a//b", False),
    ("build.sbt", True), (".jvmopts", True), ("src/main/Foo.scala", True), ("docs/a b/c.md", True),
])
def test_ntfs_validator(path, ok):
    assert is_ntfs_valid_path(path) is ok


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.delenv("REPO_RUNNER_MIN_FREE_MB", raising=False)
    monkeypatch.setattr(rm.shutil, "disk_usage",
                        lambda _p: SimpleNamespace(total=1000 * MB, used=100 * MB, free=900 * MB))
    monkeypatch.setattr(rm.time, "sleep", lambda s: None)
    return tmp_path


def _manager(tmp_path):
    return RepoManager(Settings(workspace_dir=tmp_path))


def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.email=a@b.c", "-c", "user.name=t", *args], cwd=cwd, check=True,
                   capture_output=True)


def _make_repo(dest: Path, names):
    """Build a repo whose HEAD holds `names` (incl. NTFS-invalid ones, via update-index) but no worktree files."""
    dest.mkdir(parents=True, exist_ok=True)
    _git(dest, "init", "-q")
    for n in names:
        blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=dest, input=b"data\n", check=True,
                              capture_output=True).stdout.decode().strip()
        _git(dest, "-c", "core.protectNTFS=false", "update-index", "--add", "--cacheinfo", f"100644,{blob},{n}")
    _git(dest, "commit", "-q", "-m", "i")
    _git(dest, "rm", "-r", "-q", "--cached", ".")  # empty index, empty worktree = failed checkout state
    _git(dest, "read-tree", "--empty")


def _fake_clone(monkeypatch, names, stderr=NTFS_ERR):
    def run(cmd, **kw):
        if cmd[:2] == ["git", "clone"]:
            _make_repo(Path(cmd[-1]), names)
            return SimpleNamespace(returncode=128, stdout="", stderr=stderr)
        return real(cmd, **kw)
    real = subprocess.run
    monkeypatch.setattr(rm.subprocess, "run", run)


def test_recovery_checks_out_valid_paths(env, monkeypatch):
    _fake_clone(monkeypatch, ["build.sbt", "src/A.scala", ".jvmopts ", "a<b>.md", "x*y"])
    out = _manager(env)._clone_locked("https://github.com/o/r", "r", "o", "https://github.com/o/r", env / "r")
    assert (out / "build.sbt").is_file() and (out / "src" / "A.scala").is_file()
    assert not (out / rm.INCOMPLETE_CLONE_MARKER).exists()
    assert rm._is_usable_clone(out)


def test_recovery_failure_keeps_cleanup_and_raises(env, monkeypatch):
    _fake_clone(monkeypatch, [".jvmopts ", "a<b>.md"])  # no valid path at all
    with pytest.raises(RuntimeError, match="Git clone failed"):
        _manager(env)._clone_locked("https://github.com/o/r", "r", "o", "https://github.com/o/r", env / "r")
    assert (env / "r" / rm.INCOMPLETE_CLONE_MARKER).exists()
    assert not rm._is_usable_clone(env / "r")


@pytest.mark.parametrize("stderr", [
    "error: invalid path 'a '\n",  # no "checkout failed" line
    "warning: Clone succeeded, but checkout failed.",  # no invalid path
    "fatal: unable to access: Could not resolve host: github.com",
    "remote: Repository not found.\nfatal: repository 'x' not found 404",
])
def test_other_failures_not_recovered(env, monkeypatch, stderr):
    called = []
    monkeypatch.setattr(rm, "_recover_ntfs_checkout", lambda d: called.append(d) or True)
    _fake_clone(monkeypatch, ["build.sbt"], stderr=stderr)
    with pytest.raises(RuntimeError, match="Git clone failed"):
        _manager(env)._clone_locked("https://github.com/o/r", "r", "o", "https://github.com/o/r", env / "r")
    assert called == []
    assert (env / "r" / rm.INCOMPLETE_CLONE_MARKER).exists()


def test_normal_clone_unchanged(env, monkeypatch):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        (Path(cmd[-1]) / ".git" / "objects").mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    monkeypatch.setattr(rm.subprocess, "run", run)
    out = _manager(env)._clone_locked("https://github.com/o/r", "r", "o", "https://github.com/o/r", env / "r")
    assert len(calls) == 1 and rm._is_usable_clone(out)


def test_network_retry_still_applies(env, monkeypatch):
    results = ["fatal: Could not resolve host: github.com", 0]
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        r = results[len(calls) - 1]
        if r == 0:
            (Path(cmd[-1]) / ".git" / "objects").mkdir(parents=True, exist_ok=True)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=128, stdout="", stderr=r)
    monkeypatch.setattr(rm.subprocess, "run", run)
    _manager(env)._clone_locked("https://github.com/o/r", "r", "o", "https://github.com/o/r", env / "r")
    assert len(calls) == 2
