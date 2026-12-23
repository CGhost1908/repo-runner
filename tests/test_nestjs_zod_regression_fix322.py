"""Fix #322: BenLorantfy/nestjs-zod gerilemesi (pnpm 12.30.1 `vite: command not found`); ag ve surec yok.

Kanit: trial-log c022281 -> ilk kurulum `Packages: +1218` + ERR_PNPM_IGNORED_BUILDS, bayrakli yeniden deneme
`Already up to date`, sonra `vite: command not found`. Fix #161 davranisi (bayrakli tek yeniden deneme) korunur.
"""
import pytest

from backend.services import env_manager as em
from backend.services.env_manager import EnvManager

FLAG = "--config.strict-dep-builds=false"
FIRST = ["Packages: +1218 (100% downloaded)", "Error: ERR_PNPM_IGNORED_BUILDS",
         "  ╰─▶ Ignored build scripts: esbuild@0.28.2"]
UPTODATE = ["Already up to date", "Done in 79ms using pnpm v12.30.1"]


@pytest.fixture
def mgr(monkeypatch):
    m = EnvManager.__new__(EnvManager)
    m._active_procs = {}
    monkeypatch.setattr(em, "resolve_node_cmd", lambda t: list(t))
    monkeypatch.setattr(em.subprocess, "run",
                        lambda cmd, **kw: em.subprocess.CompletedProcess(cmd, 0, stdout="12.30.1\n"))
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


def test_already_up_to_date_after_failed_first_install_relinks_with_force(mgr, monkeypatch, tmp_path):
    calls = _fake(mgr, monkeypatch, [(1, FIRST), (0, UPTODATE), (0, [])])
    logs = []
    assert mgr.install_dependencies(tmp_path, "pnpm install", logs.append) is True
    assert calls == [["pnpm", "install"], ["pnpm", "install", FLAG], ["pnpm", "install", FLAG, "--force"]]
    assert any("--force" in l and l.startswith("[RETRY]") for l in logs)


def test_real_retry_install_is_not_forced_again(mgr, monkeypatch, tmp_path):  # mevcut Fix #161 davranisi
    calls = _fake(mgr, monkeypatch, [(1, FIRST), (0, ["Packages: +1218", "Done in 40s"])])
    assert mgr.install_dependencies(tmp_path, "pnpm install", lambda l: None) is True
    assert calls == [["pnpm", "install"], ["pnpm", "install", FLAG]]


def test_clean_first_install_never_forced(mgr, monkeypatch, tmp_path):
    calls = _fake(mgr, monkeypatch, [(0, UPTODATE)])
    assert mgr.install_dependencies(tmp_path, "pnpm install", lambda l: None) is True
    assert calls == [["pnpm", "install"]]


def test_force_failure_is_reported(mgr, monkeypatch, tmp_path):
    calls = _fake(mgr, monkeypatch, [(1, FIRST), (0, UPTODATE), (1, ["Error: x"])])
    assert mgr.install_dependencies(tmp_path, "pnpm install", lambda l: None) is False
    assert len(calls) == 3


def test_other_package_managers_untouched():
    assert EnvManager._pnpm_relink_tokens(["npm", "install", "--legacy-peer-deps"], "ERR_PNPM_IGNORED_BUILDS Packages: +1",
                                          "Already up to date") is None
