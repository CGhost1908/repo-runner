"""Fix #161: pnpm ERR_PNPM_IGNORED_BUILDS -> tek, betik onaysiz yeniden deneme (--config.strict-dep-builds=false)."""
import subprocess
from pathlib import Path

import pytest

from backend.services import env_manager as em
from backend.services.env_manager import EnvManager
from backend.services.node_pm import containerize_node_service, npm_peer_retry

FLAG = "--config.strict-dep-builds=false"
ERR = ["Progress: done", "Error: ERR_PNPM_IGNORED_BUILDS",
       "  ╰─▶ Ignored build scripts: better-sqlite3@12.10.0, esbuild@0.25.12", "[ERROR] x"]


@pytest.fixture
def mgr(monkeypatch):
    m = EnvManager.__new__(EnvManager)
    m._active_procs = {}
    monkeypatch.setattr(em, "resolve_node_cmd", lambda t: list(t))
    return m


def _fake(mgr, monkeypatch, results, version="11.0.1"):
    """results: [(rc, lines)] -> her _run_pip_cmd cagrisi sirayla bir tanesini tuketir; ag/surec yok."""
    calls = []

    def run(cmd, repo_dir, log_cb=None, run_id=""):
        calls.append(list(cmd))
        rc, lines = results[len(calls) - 1]
        for ln in lines:
            log_cb and log_cb(ln)
        return rc

    monkeypatch.setattr(mgr, "_run_pip_cmd", run)
    vcalls = []

    def sp_run(cmd, **kw):
        vcalls.append(cmd)
        if version is None:
            raise OSError("yok")
        return subprocess.CompletedProcess(cmd, 0, stdout=version + "\n")

    monkeypatch.setattr(em.subprocess, "run", sp_run)
    return calls, vcalls


def test_ignored_builds_retries_once_with_flag_and_warns(mgr, monkeypatch, tmp_path):
    calls, _ = _fake(mgr, monkeypatch, [(1, ERR), (0, [])])
    logs = []
    assert mgr.install_dependencies(tmp_path, "pnpm install", logs.append) is True
    assert calls == [["pnpm", "install"], ["pnpm", "install", FLAG]]
    warn = [l for l in logs if l.startswith("[WARN]")]
    assert warn and "better-sqlite3@12.10.0, esbuild@0.25.12" in warn[0] and "ONAYLANMADI" in warn[0]


def test_retry_failure_is_reported_not_hidden(mgr, monkeypatch, tmp_path):
    calls, _ = _fake(mgr, monkeypatch, [(1, ERR), (1, ["Error: other"])])
    assert mgr.install_dependencies(tmp_path, "pnpm install", lambda l: None) is False
    assert len(calls) == 2  # ucuncu deneme yok


def test_success_command_unchanged_and_no_version_probe(mgr, monkeypatch, tmp_path):
    calls, vcalls = _fake(mgr, monkeypatch, [(0, ["done"])])
    assert mgr.install_dependencies(tmp_path, "pnpm install --frozen-lockfile", None) is True
    assert calls == [["pnpm", "install", "--frozen-lockfile"]] and vcalls == []


def test_other_pnpm_error_no_retry(mgr, monkeypatch, tmp_path):
    calls, _ = _fake(mgr, monkeypatch, [(1, ["ERR_PNPM_FETCH_404 not found"])])
    assert mgr.install_dependencies(tmp_path, "pnpm install", None) is False
    assert len(calls) == 1


@pytest.mark.parametrize("version", ["10.2.9", "9.15.0", "8.6.0", None, "garbage"])
def test_old_or_unknown_pnpm_version_keeps_command(mgr, monkeypatch, tmp_path, version):
    calls, _ = _fake(mgr, monkeypatch, [(1, ERR)], version=version)
    assert mgr.install_dependencies(tmp_path, "pnpm install", None) is False
    assert calls == [["pnpm", "install"]]


@pytest.mark.parametrize("version", ["10.3.0", "10.30.1", "11.0.1"])
def test_supported_versions_retry(mgr, monkeypatch, tmp_path, version):
    calls, _ = _fake(mgr, monkeypatch, [(1, ERR), (0, [])], version=version)
    assert mgr.install_dependencies(tmp_path, "pnpm install", None) is True
    assert calls[1][-1] == FLAG


@pytest.mark.parametrize("cmd", ["npm install", "yarn install", "yarn"])
def test_npm_and_yarn_unaffected(mgr, monkeypatch, tmp_path, cmd):
    calls, _ = _fake(mgr, monkeypatch, [(1, ERR)])
    assert mgr.install_dependencies(tmp_path, cmd, None) is False
    assert len(calls) == 1 and FLAG not in calls[0]


def test_no_repo_files_written(mgr, monkeypatch, tmp_path):
    _fake(mgr, monkeypatch, [(1, ERR), (0, [])])
    mgr.install_dependencies(tmp_path, "pnpm install", None)
    assert list(tmp_path.iterdir()) == []


def test_flag_not_added_twice(mgr, monkeypatch, tmp_path):
    calls, _ = _fake(mgr, monkeypatch, [(1, ERR)])
    assert mgr.install_dependencies(tmp_path, f"pnpm install {FLAG}", None) is False
    assert len(calls) == 1


# ---- konteyner yolu
def _svc(install):
    return {"port": 3000, "framework": "node", "working_dir": ".", "install_command": install,
            "run_command": "pnpm run dev"}


def test_container_pnpm_install_has_guarded_retry(tmp_path):
    cmd = containerize_node_service(_svc("pnpm install"), tmp_path, 20)["run_command"]
    assert f"pnpm install {FLAG}" in cmd and "grep -q ERR_PNPM_IGNORED_BUILDS" in cmd
    assert cmd.index("grep -q") < cmd.index(f"install {FLAG}")


def test_container_npm_and_yarn_unchanged(tmp_path):
    for inst in ("npm install", "yarn install"):
        cmd = containerize_node_service({**_svc(inst), "run_command": "npm run dev"}, tmp_path, 20)["run_command"]
        assert FLAG not in cmd and f"({npm_peer_retry(inst)} && touch" in cmd  # Fix #774
