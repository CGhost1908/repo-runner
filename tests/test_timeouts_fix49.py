import shutil
import subprocess
from types import SimpleNamespace

import pytest

from backend.config import Settings
from backend.services import contribution, discovery
from backend.services.repo_manager import RepoManager


@pytest.fixture(autouse=True)
def isolated_token_cache(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    discovery._reset_token_cache()
    yield
    discovery._reset_token_cache()


def test_contribution_git_clone_uses_timeout_600_and_devnull(tmp_path):
    calls = []

    def fake_runner(cmd, **kw):
        calls.append((cmd, kw))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    contribution._git(["clone", "https://example.com/org/repo.git", str(tmp_path / "repo")], tmp_path, runner=fake_runner)

    assert len(calls) == 1
    cmd, kw = calls[0]
    assert cmd[:2] == ["git", "clone"]
    assert kw["timeout"] == 600
    assert kw["stdin"] is subprocess.DEVNULL
    assert kw["shell"] is False


@pytest.mark.parametrize(
    "args",
    [
        ["fetch", "upstream"],
        ["status", "--porcelain"],
        ["push", "-u", "origin", "main"],
    ],
)
def test_contribution_git_other_commands_use_timeout_60_and_devnull(tmp_path, args):
    calls = []

    def fake_runner(cmd, **kw):
        calls.append((cmd, kw))
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    out = contribution._git(args, tmp_path, runner=fake_runner)

    assert out == "ok"
    assert len(calls) == 1
    cmd, kw = calls[0]
    assert cmd == ["git", *args]
    assert kw["timeout"] == 60
    assert kw["stdin"] is subprocess.DEVNULL


def test_contribution_git_timeout_raises_contribution_error_with_details(tmp_path):
    def fake_runner(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kw["timeout"])

    with pytest.raises(contribution.ContributionError) as exc_info:
        contribution._git(["fetch", "upstream"], tmp_path, runner=fake_runner)

    msg = str(exc_info.value)
    assert "60s" in msg
    assert "git fetch upstream" in msg


def test_contribution_git_env_sets_git_terminal_prompt_zero(tmp_path):
    calls = []

    def fake_runner(cmd, **kw):
        calls.append((cmd, kw))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    contribution._git(["status"], tmp_path, runner=fake_runner, env={"CUSTOM_KEY": "val"})
    assert calls[0][1]["env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert calls[0][1]["env"]["CUSTOM_KEY"] == "val"

    contribution._git(["status"], tmp_path, runner=fake_runner)
    assert "env" not in calls[1][1]


def test_contribution_push_branch_timeout_masks_token(tmp_path):
    secret = "ghp_super_secret_token_49"

    def fake_runner(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kw["timeout"])

    with pytest.raises(contribution.ContributionError) as exc_info:
        contribution.push_branch(tmp_path, f"branch-{secret}", token=secret, runner=fake_runner)

    msg = str(exc_info.value)
    assert "60s" in msg
    assert secret not in msg
    assert "***" in msg


def test_repo_manager_clone_passes_timeout_600_and_devnull(monkeypatch, tmp_path):
    ws = tmp_path / "workspaces"
    ws.mkdir()
    rm = RepoManager(Settings(workspace_dir=ws))
    calls = []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    dest = rm._clone_repo("https://github.com/org/sample-repo")

    assert dest == ws / "sample-repo"
    assert len(calls) == 1
    cmd, kw = calls[0]
    assert cmd[0:2] == ["git", "clone"]
    assert kw["timeout"] == 600
    assert kw["stdin"] is subprocess.DEVNULL


def test_repo_manager_clone_timeout_raises_runtime_error(monkeypatch, tmp_path):
    ws = tmp_path / "workspaces"
    ws.mkdir()
    rm = RepoManager(Settings(workspace_dir=ws))

    def fake_run(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kw["timeout"])

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(RuntimeError, match="600s"):
        rm._clone_repo("https://github.com/org/slow-repo")


def test_discovery_token_gh_passes_timeout_10_devnull_and_prompt_disabled(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw))
        return SimpleNamespace(returncode=0, stdout="  gh-tok-49  \n", stderr="")

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gh")
    monkeypatch.setattr(subprocess, "run", fake_run)

    token = discovery._token()

    assert token == "gh-tok-49"
    assert len(calls) == 1
    cmd, kw = calls[0]
    assert cmd == ["gh", "auth", "token"]
    assert kw["timeout"] == 10
    assert kw["stdin"] is subprocess.DEVNULL
    assert kw["env"]["GH_PROMPT_DISABLED"] == "1"
    assert kw["env"]["GH_NO_UPDATE_NOTIFIER"] == "1"


def test_discovery_token_gh_timeout_returns_none_without_crashing(monkeypatch):
    def fake_run(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kw["timeout"])

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gh")
    monkeypatch.setattr(subprocess, "run", fake_run)

    assert discovery._token() is None


def test_discovery_token_github_token_env_skips_gh(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "env-tok-49")
    calls = []
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gh")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: calls.append((a, kw)))

    assert discovery._token() == "env-tok-49"
    assert calls == []


def test_discovery_token_empty_github_token_falls_back_to_gh(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "")
    calls = []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw))
        return SimpleNamespace(returncode=0, stdout="fallback-tok\n", stderr="")

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gh")
    monkeypatch.setattr(subprocess, "run", fake_run)

    assert discovery._token() == "fallback-tok"
    assert len(calls) == 1


def test_discovery_token_gh_missing_or_oserror_returns_none(monkeypatch):
    calls = []
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: calls.append((a, kw)))

    assert discovery._token() is None
    assert calls == []

    discovery._reset_token_cache()
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gh")

    def raise_oserror(cmd, **kw):
        raise OSError("gh binary not executable")

    monkeypatch.setattr(subprocess, "run", raise_oserror)

    assert discovery._token() is None
