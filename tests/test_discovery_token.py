import shutil
import subprocess
from types import SimpleNamespace

import pytest

from backend.services import discovery


@pytest.fixture(autouse=True)
def clean_token_cache(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    discovery._reset_token_cache()
    yield
    discovery._reset_token_cache()


def test_github_token_env_skips_gh(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "env-token-123")
    calls = []
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gh")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: calls.append((a, kw)))

    assert discovery._token() == "env-token-123"
    assert calls == []


def test_gh_returns_token_with_timeout_and_devnull(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw))
        return SimpleNamespace(returncode=0, stdout="gh-tok-abc\n")

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gh")
    monkeypatch.setattr(subprocess, "run", fake_run)

    assert discovery._token() == "gh-tok-abc"
    assert len(calls) == 1
    cmd, kw = calls[0]
    assert cmd == ["gh", "auth", "token"]
    assert kw["timeout"] == 10
    assert kw["stdin"] is subprocess.DEVNULL


def test_gh_timeout_returns_none(monkeypatch):
    def fake_run(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=10)

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gh")
    monkeypatch.setattr(subprocess, "run", fake_run)

    assert discovery._token() is None


def test_gh_missing_returns_none(monkeypatch):
    calls = []
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: calls.append((a, kw)))

    assert discovery._token() is None
    assert calls == []


def test_second_call_uses_process_cache(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw))
        return SimpleNamespace(returncode=0, stdout="cached-tok\n")

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gh")
    monkeypatch.setattr(subprocess, "run", fake_run)

    assert discovery._token() == "cached-tok"
    assert discovery._token() == "cached-tok"
    assert len(calls) == 1


def test_gh_env_disables_prompt_and_update_notifier(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw))
        return SimpleNamespace(returncode=0, stdout="tok\n")

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gh")
    monkeypatch.setattr(subprocess, "run", fake_run)

    discovery._token()
    env = calls[0][1]["env"]
    assert env["GH_PROMPT_DISABLED"] == "1"
    assert env["GH_NO_UPDATE_NOTIFIER"] == "1"
