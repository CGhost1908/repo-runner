"""Fix #114: calistirma klonu satir sonlarini degistirmez (Docker icinde CRLF'li gradlew 'not found' verir)."""
import subprocess
from types import SimpleNamespace

from backend.config import Settings
from backend.services.repo_manager import RepoManager, clone_env


def test_clone_env_appends_autocrlf_false_after_existing_entries():
    base = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.autocrlf", "GIT_CONFIG_VALUE_0": "true", "X": "1"}
    env = clone_env(base)
    assert env["GIT_CONFIG_COUNT"] == "2"
    assert (env["GIT_CONFIG_KEY_1"], env["GIT_CONFIG_VALUE_1"]) == ("core.autocrlf", "false")
    assert env["X"] == "1" and base["GIT_CONFIG_COUNT"] == "1"  # girdi degismez


def test_clone_env_starts_from_zero():
    env = clone_env({})
    assert (env["GIT_CONFIG_COUNT"], env["GIT_CONFIG_KEY_0"], env["GIT_CONFIG_VALUE_0"]) == ("1", "core.autocrlf", "false")


def test_repo_manager_clone_disables_autocrlf(monkeypatch, tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    calls = []
    monkeypatch.setattr(subprocess, "run",
                        lambda cmd, **kw: calls.append((cmd, kw)) or SimpleNamespace(returncode=0, stdout="", stderr=""))
    RepoManager(Settings(workspace_dir=ws))._clone_repo("https://github.com/org/app")
    cmd, kw = calls[0]
    assert cmd[:2] == ["git", "clone"]
    assert cmd[2:4] == ["-c", "core.autocrlf=false"]
    assert kw["env"]["GIT_CONFIG_VALUE_" + str(int(kw["env"]["GIT_CONFIG_COUNT"]) - 1)] == "false"


def _git(*args, cwd, env=None):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, stdin=subprocess.DEVNULL, env=env)


def test_real_clone_keeps_lf_even_when_autocrlf_true(tmp_path):
    """Gercek git: kullanicinin autocrlf=true ayari olsa bile betik LF kalir."""
    src = tmp_path / "src"
    src.mkdir()
    _git("init", "-q", cwd=src)
    _git("config", "core.autocrlf", "false", cwd=src)
    (src / "gradlew").write_bytes(b"#!/bin/sh\necho ok\n")
    _git("add", "gradlew", cwd=src)
    _git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init", cwd=src)

    dest = tmp_path / "dest"
    user_env = clone_env({**__import__("os").environ, "GIT_CONFIG_COUNT": "0"})
    # Once kullanicinin ayarini taklit et (autocrlf=true), sonra Fix #114 ortamini uygula.
    sim = {**user_env, "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.autocrlf", "GIT_CONFIG_VALUE_0": "true"}
    _git("clone", "-q", "-c", "core.autocrlf=false", src.as_uri(), str(dest), cwd=tmp_path, env=clone_env(sim))
    assert (dest / "gradlew").read_bytes() == b"#!/bin/sh\necho ok\n"

    # Karsi ornek: duzeltme olmadan ayni ayar CRLF uretir (testin anlamli oldugunu gosterir).
    bad = tmp_path / "bad"
    _git("clone", "-q", src.as_uri(), str(bad), cwd=tmp_path, env=sim)
    assert b"\r\n" in (bad / "gradlew").read_bytes()
