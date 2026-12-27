"""Fix #162: npm install yalniz ERESOLVE ile dusunce bir kez --legacy-peer-deps ile yeniden denenir."""
import subprocess

import pytest

from backend.services import env_manager as em
from backend.services.env_manager import EnvManager

ERESOLVE = ["npm error code ERESOLVE", "npm error ERESOLVE could not resolve",
            "npm error Fix the upstream dependency conflict, or retry this command with --force or --legacy-peer-deps"]


@pytest.fixture
def mgr(monkeypatch):
    m = EnvManager.__new__(EnvManager)
    m._active_procs = {}
    monkeypatch.setattr(em, "resolve_node_cmd", lambda t: list(t))
    return m


def _fake(mgr, monkeypatch, results):
    calls = []

    def run(cmd, repo_dir, log_cb=None, run_id=""):
        calls.append(list(cmd))
        rc, lines = results[len(calls) - 1]
        for ln in lines:
            log_cb and log_cb(ln)
        return rc

    monkeypatch.setattr(mgr, "_run_pip_cmd", run)
    monkeypatch.setattr(em.subprocess, "run", lambda *a, **k: pytest.fail("surum sorgusu beklenmiyordu"))
    return calls


def test_eresolve_retries_once_and_logs(mgr, monkeypatch, tmp_path):
    calls = _fake(mgr, monkeypatch, [(1, ERESOLVE), (0, [])])
    logs = []
    assert mgr.install_dependencies(tmp_path, "npm install", logs.append) is True
    assert calls == [["npm", "install"], ["npm", "install", "--legacy-peer-deps"]]
    assert any("[RETRY]" in l and "--legacy-peer-deps" in l for l in logs)
    assert all("--force" not in c for c in calls)


@pytest.mark.parametrize("line", ["npm error Could not resolve dependency:", "npm error conflicting peer dependency: x@1"])
def test_other_resolve_phrases_retry(mgr, monkeypatch, tmp_path, line):
    calls = _fake(mgr, monkeypatch, [(1, [line]), (0, [])])
    assert mgr.install_dependencies(tmp_path, "npm install", None) is True
    assert len(calls) == 2


def test_retry_limit_is_one(mgr, monkeypatch, tmp_path):
    calls = _fake(mgr, monkeypatch, [(1, ERESOLVE), (1, ERESOLVE)])
    assert mgr.install_dependencies(tmp_path, "npm install", None) is False
    assert len(calls) == 2


def test_success_unchanged(mgr, monkeypatch, tmp_path):
    calls = _fake(mgr, monkeypatch, [(0, ["added 10 packages"])])
    assert mgr.install_dependencies(tmp_path, "npm install", None) is True
    assert calls == [["npm", "install"]]


@pytest.mark.parametrize("line", ["npm error code E404", "npm error code ENOTFOUND", "npm error code EACCES"])
def test_wrong_error_type_no_retry(mgr, monkeypatch, tmp_path, line):
    calls = _fake(mgr, monkeypatch, [(1, [line])])
    assert mgr.install_dependencies(tmp_path, "npm install", None) is False
    assert len(calls) == 1


@pytest.mark.parametrize("rc", [-9, 0])
def test_killed_process_no_retry(mgr, monkeypatch, tmp_path, rc):
    calls = _fake(mgr, monkeypatch, [(rc, ERESOLVE)])
    mgr.install_dependencies(tmp_path, "npm install", None)
    assert len(calls) == 1


@pytest.mark.parametrize("rc_line", ["legacy-peer-deps=true", "  legacy-peer-deps = true", "legacy_peer_deps=true"])
def test_npmrc_already_set_no_retry(mgr, monkeypatch, tmp_path, rc_line):
    (tmp_path / ".npmrc").write_text("registry=https://x\n" + rc_line + "\n", encoding="utf-8")
    calls = _fake(mgr, monkeypatch, [(1, ERESOLVE)])
    assert mgr.install_dependencies(tmp_path, "npm install", None) is False
    assert len(calls) == 1


def test_unrelated_npmrc_still_retries(mgr, monkeypatch, tmp_path):
    (tmp_path / ".npmrc").write_text("registry=https://x\n# legacy-peer-deps\n", encoding="utf-8")
    calls = _fake(mgr, monkeypatch, [(1, ERESOLVE), (0, [])])
    assert mgr.install_dependencies(tmp_path, "npm install", None) is True
    assert len(calls) == 2


def test_flag_already_in_command_no_retry(mgr, monkeypatch, tmp_path):
    calls = _fake(mgr, monkeypatch, [(1, ERESOLVE)])
    assert mgr.install_dependencies(tmp_path, "npm install --legacy-peer-deps", None) is False
    assert len(calls) == 1


@pytest.mark.parametrize("cmd", ["pnpm install", "yarn install", "yarn"])
def test_other_managers_unaffected(mgr, monkeypatch, tmp_path, cmd):
    calls = _fake(mgr, monkeypatch, [(1, ERESOLVE)])
    assert mgr.install_dependencies(tmp_path, cmd, None) is False
    assert len(calls) == 1 and "--legacy-peer-deps" not in calls[0]


def test_npm_ci_retries_once_fix807(mgr, monkeypatch, tmp_path):
    """Fix #807: kilit dosyasi es bagimlilik uyusmazligiyla uretilmisse `npm ci` de ERESOLVE verir (streamlit-echarts)."""
    calls = _fake(mgr, monkeypatch, [(1, ERESOLVE), (0, [])])
    assert mgr.install_dependencies(tmp_path, "npm ci", None) is True
    assert calls == [["npm", "ci"], ["npm", "ci", "--legacy-peer-deps"]]
