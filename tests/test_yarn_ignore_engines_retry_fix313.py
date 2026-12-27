"""Fix #313: yarn v1 `The engine "node" is incompatible` ile dusunce bir kez --ignore-engines ile yeniden denenir."""
import pytest

from backend.services import env_manager as em
from backend.services.env_manager import EnvManager

ENGINE = ['error nypm@0.2.0: The engine "node" is incompatible with this module. Expected version "^14.16.0 || ^18.0.0". Got "24.19.0"',
          "error Found incompatible module."]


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
    return calls


def test_engine_error_retries_once_with_ignore_engines(mgr, monkeypatch, tmp_path):
    calls = _fake(mgr, monkeypatch, [(1, ENGINE), (0, [])])
    logs = []
    assert mgr.install_dependencies(tmp_path, "yarn install", logs.append) is True
    assert calls == [["yarn", "install"], ["yarn", "install", "--ignore-engines"]]
    assert any("[RETRY]" in l and "--ignore-engines" in l for l in logs)


def test_retry_limit_is_one(mgr, monkeypatch, tmp_path):
    calls = _fake(mgr, monkeypatch, [(1, ENGINE), (1, ENGINE)])
    assert mgr.install_dependencies(tmp_path, "yarn install", None) is False
    assert len(calls) == 2


def test_flag_already_present_no_retry(mgr, monkeypatch, tmp_path):
    calls = _fake(mgr, monkeypatch, [(1, ENGINE)])
    assert mgr.install_dependencies(tmp_path, "yarn install --ignore-engines", None) is False
    assert len(calls) == 1


def test_other_yarn_failure_no_retry(mgr, monkeypatch, tmp_path):
    calls = _fake(mgr, monkeypatch, [(1, ["error An unexpected error occurred: network"])])
    assert mgr.install_dependencies(tmp_path, "yarn install", None) is False
    assert len(calls) == 1


def test_npm_unaffected(mgr, monkeypatch, tmp_path):
    calls = _fake(mgr, monkeypatch, [(1, ENGINE)])
    assert mgr.install_dependencies(tmp_path, "npm install", None) is False
    assert len(calls) == 1


def test_success_unchanged(mgr, monkeypatch, tmp_path):
    calls = _fake(mgr, monkeypatch, [(0, ["Done"])])
    assert mgr.install_dependencies(tmp_path, "yarn install", None) is True
    assert calls == [["yarn", "install"]]
