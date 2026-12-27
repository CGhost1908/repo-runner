"""Fix #189: pnpm deposundan dosya alinamazsa (ERR_PNPM_ENOENT copyfile / failed to import) tek, ayni komutla yeniden deneme."""
import pytest

from backend.services import env_manager as em
from backend.services.env_manager import EnvManager

NAVO = [r" ERR_PNPM_ENOENT  ENOENT: no such file or directory, copyfile 'C:\Users\x\AppData\Local\pnpm\store\v10\files\03\ab' -> 'C:\ws\node_modules\.pnpm\a'",
        "[ERROR] Dependency installation failed!"]
WAKA = ["Error:   × installing dependencies",
        r'  ╰─▶ failed to import "C:\\Users\\x\\AppData\\Local\\pnpm\\store\\v11\\files\\00\\ab" to "C:\\ws\\node_modules\\.pnpm\\l"']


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


@pytest.mark.parametrize("lines", [NAVO, WAKA])
def test_store_import_failure_retries_once_same_command(mgr, monkeypatch, tmp_path, lines):
    calls = _fake(mgr, monkeypatch, [(1, lines), (0, [])])
    logs = []
    assert mgr.install_dependencies(tmp_path, "pnpm install", logs.append) is True
    assert calls == [["pnpm", "install"], ["pnpm", "install"]]
    assert any(l.startswith("[RETRY]") for l in logs)


def test_retry_failure_reported_and_no_third_attempt(mgr, monkeypatch, tmp_path):
    calls = _fake(mgr, monkeypatch, [(1, NAVO), (1, NAVO)])
    assert mgr.install_dependencies(tmp_path, "pnpm install", lambda l: None) is False
    assert len(calls) == 2


def test_unrelated_pnpm_failure_and_other_managers_unchanged(mgr, monkeypatch, tmp_path):
    calls = _fake(mgr, monkeypatch, [(1, ["Error: ERR_PNPM_NO_MATCHING_VERSION foo"])])
    assert mgr.install_dependencies(tmp_path, "pnpm install", lambda l: None) is False
    assert calls == [["pnpm", "install"]]
    calls = _fake(mgr, monkeypatch, [(1, NAVO)])
    assert mgr.install_dependencies(tmp_path, "npm install", lambda l: None) is False
    assert len(calls) == 1
    calls = _fake(mgr, monkeypatch, [(0, [])])
    assert mgr.install_dependencies(tmp_path, "pnpm install", lambda l: None) is True
    assert len(calls) == 1
