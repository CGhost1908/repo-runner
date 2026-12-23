"""Fix #226: Windows komut cozumu (`spawn pnpm ENOENT`, cmd.exe `'bin' is not recognized`) -> AYNI komut Linux konteynerinde.

Kanit (results.jsonl son kayit): openwaka/openwaka (1044) `node scripts/with-root-env.mjs pnpm --filter ... start` ->
`Error: spawn pnpm ENOENT` (errno -4058); cloudcmd/deepword (930 sonrasi, son kayit) `madrun start` -> `> bin/deepword.js package.json`,
`'bin' is not recognized as an internal or external command`. Yol (b), ust sinir 1. Surec/Docker/ag yok.
"""
import json

import pytest

from backend.services import node_pm, windows_container as wc

SPAWN = ["$ node scripts/with-root-env.mjs pnpm --filter @waka/web start", "node:events:487",
         "Error: spawn pnpm ENOENT", "  errno: -4058,", "  code: 'ENOENT',", "[ERROR] Application process exited unexpectedly (Exit code: 1)."]
CMD = ["> deepword@12.0.0 start", "> madrun start", "> bin/deepword.js package.json",
       "'bin' is not recognized as an internal or external command,", "operable program or batch file.",
       "Command failed: bin/deepword.js package.json"]


@pytest.fixture
def win(monkeypatch):
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda n: "docker" if n == "docker" else None)
    monkeypatch.setattr(node_pm, "docker_node_tag_exists", lambda tag: True)
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 24)


def _repo(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({"name": "x"}), encoding="utf-8")
    return tmp_path


def _svc(**kw):
    return {"framework": "node", "install_command": "npm install", "run_command": "PORT=8301 npm start",
            "port": 8301, "working_dir": ".", **kw}


@pytest.mark.parametrize("lines", [SPAWN, CMD, ["Error: spawn npm ENOENT"], ["Error: spawn yarn.cmd ENOENT"],
                                   ["'tsc' is not recognized as an internal or external command,"]])
def test_signature_families(lines):
    assert wc.windows_signature(lines) == wc.Signature("cmd_resolution", "#226")


@pytest.mark.parametrize("lines", [
    ["sh: 1: vite: not found"], ["bash: bin/x.js: Permission denied"], ["Error: spawn node ENOENT"],
    ["Error: spawn git ENOENT"], ["is not recognized"], ["command not found: pnpm"], [],
])
def test_other_failures_are_not_this_signature(lines):
    assert wc.windows_signature(lines) is None


def test_pnpm_store_keeps_priority():
    lines = [r" ERR_PNPM_ENOENT  ENOENT: stat 'C:\Users\X\pnpm\store\v10\files\1'", "Error: spawn pnpm ENOENT"]
    assert wc.windows_signature(lines).family == "pnpm_store"


def test_same_npm_command_runs_in_node_image(win, tmp_path):
    out, sig = wc.plan_retry({}, CMD, _svc(), _repo(tmp_path))
    cmd = out["run_command"]
    assert sig.fix == "#226" and " node:24 sh -c " in cmd
    assert "npm install" in cmd and "npm start" in cmd and "-p 8301:8301" in cmd and "corepack" not in cmd


def test_pnpm_command_gets_pnpm_prep(win, tmp_path):
    svc = _svc(install_command="pnpm install", run_command="PORT=8315 pnpm start", port=8315)
    out, _ = wc.plan_retry({}, SPAWN, svc, _repo(tmp_path))
    assert "corepack enable" in out["run_command"] and "pnpm start" in out["run_command"]


def test_retry_cap_is_one(win, tmp_path):
    repo, run = _repo(tmp_path), {}
    assert wc.plan_retry(run, SPAWN, _svc(), repo) is not None
    assert wc.plan_retry(run, SPAWN, _svc(), repo) is None
    assert run[wc.RETRY_KEY] == "cmd_resolution"


# --- regresyon: etkilenmeyen projeler ---
def test_clean_logs_leave_run_and_local_path_untouched(win, tmp_path):
    run = {}
    assert wc.plan_retry(run, ["VITE ready in 300 ms", "Local: http://localhost:8301/"], _svc(), _repo(tmp_path)) is None
    assert run == {}


def test_python_service_with_this_signature_is_not_containerized(win, tmp_path):
    svc = _svc(install_command="pip install .", run_command="python app.py", framework="flask")
    assert wc.plan_retry({}, SPAWN, svc, _repo(tmp_path)) is None


def test_not_windows_keeps_the_local_path(win, tmp_path, monkeypatch):
    monkeypatch.setattr(wc, "_is_windows", lambda: False)
    assert wc.plan_retry({}, SPAWN, _svc(), _repo(tmp_path)) is None
