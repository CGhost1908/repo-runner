"""Fix #187: git clone retries transient network errors (bounded), never permanent ones."""
import subprocess
from types import SimpleNamespace

import pytest

import backend.services.repo_manager as rm
from backend.config import Settings
from backend.services.repo_manager import RepoManager

MB = 1024 * 1024


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.delenv("REPO_RUNNER_MIN_FREE_MB", raising=False)
    monkeypatch.setattr(rm.shutil, "disk_usage",
                        lambda _p: SimpleNamespace(total=1000 * MB, used=100 * MB, free=900 * MB))
    sleeps = []
    monkeypatch.setattr(rm.time, "sleep", lambda s: sleeps.append(s))
    return tmp_path, sleeps


def _manager(tmp_path):
    return RepoManager(Settings(workspace_dir=tmp_path))


def _fake(monkeypatch, results):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        r = results[min(len(calls) - 1, len(results) - 1)]
        if r == 0:
            (__import__("pathlib").Path(cmd[-1]) / ".git").mkdir(parents=True, exist_ok=True)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=128, stdout="", stderr=r)

    monkeypatch.setattr(rm.subprocess, "run", run)
    return calls


POSITIVE = [
    "fatal: unable to access 'https://github.com/a/b/': Could not resolve host: github.com",
    "fatal: Connection reset by peer",
    "fatal: unable to access: Connection timed out after 300 ms",
    "error: RPC failed; curl 56 OpenSSL SSL_read",
    "fatal: early EOF",
    "fatal: unable to access: Failed to connect to github.com port 443 after 21000 ms",
]
NEGATIVE = [
    "fatal: repository 'https://github.com/a/b/' not found 404",
    "remote: Repository not found.",
    "fatal: Authentication failed for 'https://github.com/a/b/'",
    "fatal: could not read Username for 'https://github.com': terminal prompts disabled",
    "fatal: some other failure",
]


@pytest.mark.parametrize("sig", POSITIVE)
def test_transient_signature_retries_then_succeeds(env, monkeypatch, sig):
    tmp, sleeps = env
    calls = _fake(monkeypatch, [sig, 0])
    path = _manager(tmp)._clone_repo("https://github.com/a/b")
    assert len(calls) == 2
    assert sleeps == [rm.CLONE_RETRY_DELAY_S]
    assert (path / ".git").exists()


@pytest.mark.parametrize("sig", NEGATIVE)
def test_permanent_signature_single_attempt(env, monkeypatch, sig):
    tmp, sleeps = env
    calls = _fake(monkeypatch, [sig, 0])
    with pytest.raises(RuntimeError, match="Git clone failed"):
        _manager(tmp)._clone_repo("https://github.com/a/b")
    assert len(calls) == 1
    assert sleeps == []


def test_retry_is_capped_at_two(env, monkeypatch):
    tmp, sleeps = env
    calls = _fake(monkeypatch, [POSITIVE[0]])
    with pytest.raises(RuntimeError, match="Could not resolve host"):
        _manager(tmp)._clone_repo("https://github.com/a/b")
    assert len(calls) == 1 + rm.CLONE_RETRY_MAX == 3
    assert sleeps == [rm.CLONE_RETRY_DELAY_S] * 2
    assert (tmp / "b" / rm.INCOMPLETE_CLONE_MARKER).exists()


def test_half_clone_removed_before_retry(env, monkeypatch):
    tmp, _ = env
    seen = []
    orig = rm._rmtree_readonly_safe
    monkeypatch.setattr(rm, "_rmtree_readonly_safe", lambda p: (seen.append(p), orig(p)))
    _fake(monkeypatch, [POSITIVE[0], 0])
    _manager(tmp)._clone_repo("https://github.com/a/b")
    assert [p.name for p in seen] == ["b"]


def test_success_path_single_call_no_sleep(env, monkeypatch):
    tmp, sleeps = env
    calls = _fake(monkeypatch, [0])
    _manager(tmp)._clone_repo("https://github.com/a/b")
    assert len(calls) == 1 and sleeps == []


def test_timeout_is_not_retried(env, monkeypatch):
    tmp, sleeps = env
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(rm.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="timed out"):
        _manager(tmp)._clone_repo("https://github.com/a/b")
    assert len(calls) == 1 and sleeps == []
