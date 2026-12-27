"""Fix #228: betik Windows kabugunu reddediyorsa (MINGW/MSYS/WSL uyarisi, bash/sh yok) AYNI komut Linux konteynerinde.

Kanit (results.jsonl son kayit): next-moe/nextmoe-infra (977) `pnpm run dev` -> `bash scripts/dev.sh` -> dev-doctor:
`running under MINGW64_NT-10.0-26300 (Git Bash / MSYS) - this stack needs WSL2`; sinif posix_only. Konteynerde `uname`
Linux gorur. Yol (b), ust sinir 1. Surec/Docker/ag yok.
"""
import json

import pytest

from backend.services import node_pm, windows_container as wc

DOCTOR = ["$ bash scripts/dev.sh \"--port\" \"8315\"", "▶ dev-doctor",
          "  ✗ running under MINGW64_NT-10.0-26300 (Git Bash / MSYS) — this stack needs WSL2",
          "✗ dev-doctor: cannot continue in this shell.", "[ELIFECYCLE] Command failed with exit code 1."]


@pytest.fixture
def win(monkeypatch):
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda n: "docker" if n == "docker" else None)
    monkeypatch.setattr(node_pm, "docker_node_tag_exists", lambda tag: True)
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 24)


def _repo(tmp_path, scripts=None):
    (tmp_path / "package.json").write_text(json.dumps({"name": "x", "scripts": scripts or {}}), encoding="utf-8")
    return tmp_path


def _svc(**kw):
    return {"framework": "node", "install_command": "pnpm install", "run_command": "pnpm run dev --port 8315",
            "port": 8315, "working_dir": ".", **kw}


@pytest.mark.parametrize("lines", [
    DOCTOR,
    ["running under MSYS2, please use WSL"],
    ["This project requires WSL2 on Windows"],
    ["'bash' is not recognized as an internal or external command,"],
    ["'sh.exe' is not recognized as an internal or external command"],
    ["Uname: MSYS_NT-10.0 detected, Git Bash is not supported"],
])
def test_posix_guard_signature(lines):
    assert wc.windows_signature(lines) == wc.Signature("posix_guard", "#228")


@pytest.mark.parametrize("lines", [
    ["Server running on Linux x86_64"], ["bash: scripts/dev.sh: No such file or directory"],
    ["wsl.exe not installed"], ["Compiling msys-crate v0.1"], [],
])
def test_unrelated_lines_are_not_this_signature(lines):
    sig = wc.windows_signature(lines)
    assert sig is None or sig.family != "posix_guard"


def test_guard_beats_generic_resolution_for_bash_but_not_for_other_commands():
    assert wc.windows_signature(["'bash' is not recognized as an internal or external command"]).family == "posix_guard"
    assert wc.windows_signature(["'bin' is not recognized as an internal or external command"]).family == "cmd_resolution"


def test_same_pnpm_dev_command_runs_in_node_image(win, tmp_path):
    out, sig = wc.plan_retry({}, DOCTOR, _svc(), _repo(tmp_path, {"dev": "bash scripts/dev.sh"}))
    cmd = out["run_command"]
    assert sig.fix == "#228" and " node:24 sh -c " in cmd
    assert "pnpm install" in cmd and "pnpm run dev --port 8315" in cmd and "-p 8315:8315" in cmd


def test_retry_cap_is_one(win, tmp_path):
    repo, run = _repo(tmp_path), {}
    assert wc.plan_retry(run, DOCTOR, _svc(), repo) is not None
    assert wc.plan_retry(run, DOCTOR, _svc(), repo) is None


def test_regression_clean_run_and_non_windows_unchanged(win, tmp_path, monkeypatch):
    repo, run = _repo(tmp_path), {}
    assert wc.plan_retry(run, ["ready"], _svc(), repo) is None and run == {}
    monkeypatch.setattr(wc, "_is_windows", lambda: False)
    assert wc.plan_retry({}, DOCTOR, _svc(), repo) is None
