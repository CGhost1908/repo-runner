"""Fix #227: Windows'ta bulunmayan POSIX araci (lsof, kill, ...) -> AYNI komut Linux konteynerinde, arac konteynerde kurulur.

Kanit (results.jsonl son kayit): kromatv/kroma (1035) `bun run dev` -> server/preflight.ts `Bun.spawnSync(['lsof', ...])`,
`error: Executable not found in $PATH: "lsof"` (errno -4058). Konteynerde lsof, node imajinda da yok: `apt-get install lsof`
yalniz konteynerin icinde calisir (yerel sisteme program kurulmaz). Yol (b), ust sinir 1. Surec/Docker/ag yok.
"""
import json

import pytest

from backend.services import node_pm, windows_container as wc

KROMA = ['[server] 12 | const listeners = Bun.spawnSync([\'lsof\', \'-nP\', `-tiTCP:${port}`])',
         '[server] error: Executable not found in $PATH: "lsof"', '[server]   code: "ENOENT"',
         "[server] Bun v1.4.2 (Windows x64)", "error: script \"dev\" exited with code 1"]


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
    return {"framework": "node", "install_command": "bun install", "run_command": "PORT=8315 bun run dev",
            "port": 8315, "working_dir": ".", **kw}


@pytest.mark.parametrize("lines,tool", [
    (KROMA, "lsof"),
    (["Error: spawn lsof ENOENT"], "lsof"),
    (["'pkill' is not recognized as an internal or external command,"], "pkill"),
    (["'fuser' is not recognized as an internal or external command"], "fuser"),
    (['error: Executable not found in $PATH: "KILL"'], "kill"),
])
def test_known_posix_tool_is_the_signature(lines, tool):
    assert wc.windows_signature(lines) == wc.Signature("posix_tool", "#227", tool)


@pytest.mark.parametrize("lines", [
    ['error: Executable not found in $PATH: "ffmpeg"'], ["Error: spawn ffmpeg ENOENT"],
    ["lsof: command not found"], ["lsof -i :3000"], [],
])
def test_unknown_tools_and_linux_messages_are_not_this_signature(lines):
    sig = wc.windows_signature(lines)
    assert sig is None or sig.family != "posix_tool"


def test_posix_tool_beats_generic_resolution():
    assert wc.windows_signature(["'lsof' is not recognized as an internal or external command"]).family == "posix_tool"
    assert wc.windows_signature(["'bin' is not recognized as an internal or external command"]).family == "cmd_resolution"


def test_bun_command_runs_in_node_image_with_bun_and_tool_installed_inside(win, tmp_path):
    out, sig = wc.plan_retry({}, KROMA, _svc(), _repo(tmp_path))
    cmd = out["run_command"]
    assert sig.tool == "lsof" and " node:24 sh -c " in cmd
    assert "npm i -g bun" in cmd and "apt-get install -y --no-install-recommends lsof" in cmd
    assert "bun install" in cmd and "bun run dev" in cmd and cmd.index("apt-get") < cmd.index("bun install")


def test_tool_without_apt_package_adds_no_apt_line(win, tmp_path):
    out, _ = wc.plan_retry({}, ["Error: spawn pkill ENOENT"], _svc(install_command="npm install", run_command="npm start"),
                           _repo(tmp_path))
    assert "apt-get" not in out["run_command"] and "bun" not in out["run_command"]


def test_retry_cap_is_one(win, tmp_path):
    repo, run = _repo(tmp_path), {}
    assert wc.plan_retry(run, KROMA, _svc(), repo) is not None
    assert wc.plan_retry(run, KROMA, _svc(), repo) is None


def test_no_signature_no_change(win, tmp_path):
    run = {}
    assert wc.plan_retry(run, ["[web] ready in 120 ms"], _svc(), _repo(tmp_path)) is None and run == {}


def test_not_windows_keeps_local_path(win, tmp_path, monkeypatch):
    monkeypatch.setattr(wc, "_is_windows", lambda: False)
    assert wc.plan_retry({}, KROMA, _svc(), _repo(tmp_path)) is None
