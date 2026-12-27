"""Fix #225: pnpm deposu Windows yolunda ENOENT verirse AYNI kurulum/calistirma komutu node:<major> konteynerinde bir kez denenir.

Kanit (results.jsonl son kayit): analogjs/analog (1046) `ERR_PNPM_ENOENT ... copyfile 'C:\\Users\\...\\pnpm\\store\\v10\\files\\..'`,
opennavo/OpenNavo (1045) `ERR_PNPM_ENOENT ... stat 'C:\\Users\\...\\pnpm\\store\\v10\\files\\..'`; ikisi de install_failed.
Yol (b): yerel denemeden SONRA gunluk imzasi; ust sinir 1. Hicbir test surec, Docker ya da ag kullanmaz.
"""
import asyncio
import json
from pathlib import Path

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import node_pm, windows_container as wc

COPYFILE = (r" ERR_PNPM_ENOENT  [importPackage C:\Users\X\ws\a\node_modules\.pnpm\methods@1.1.2\node_modules\methods] "
            r"ENOENT: no such file or directory, copyfile 'C:\Users\X\AppData\Local\pnpm\store\v10\files\e2\1eb'")
STAT = (r" ERR_PNPM_ENOENT  ENOENT: no such file or directory, "
        r"stat 'C:\Users\X\AppData\Local\pnpm\store\v10\files\10\75ed'")


@pytest.fixture
def win(monkeypatch):
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda n: "docker" if n == "docker" else None)
    monkeypatch.setattr(node_pm, "docker_node_tag_exists", lambda tag: True)
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 24)


def _repo(tmp_path, engines=None):
    (tmp_path / "package.json").write_text(json.dumps({"name": "x", **({"engines": engines} if engines else {})}),
                                           encoding="utf-8")
    return tmp_path


def _svc(**kw):
    return {"framework": "node", "install_command": "pnpm install", "run_command": "PORT=8308 pnpm start",
            "port": 8308, "working_dir": ".", **kw}


@pytest.mark.parametrize("line", [COPYFILE, STAT])
def test_windows_store_path_enoent_is_the_signature(line):
    sig = wc.windows_signature(["Progress: resolved 10", line, "[ERROR] Dependency installation failed!"])
    assert sig == wc.Signature("pnpm_store", "#225")


@pytest.mark.parametrize("line", [
    r" ERR_PNPM_ENOENT  ENOENT: no such file or directory, stat '/root/.local/share/pnpm/store/v10/files/10/75'",
    " ERR_PNPM_IGNORED_BUILDS  Ignored build scripts: esbuild",
    "ENOENT: no such file or directory, copyfile 'C:\\a\\b'",
    "", "Done in 4m 34s using pnpm v12.25.1",
])
def test_linux_paths_and_other_errors_are_not_the_signature(line):
    assert wc.windows_signature([line]) is None


def test_only_the_tail_is_read():
    old = [COPYFILE] + ["noise"] * (wc.TAIL_LINES + 5)
    assert wc.windows_signature(old) is None


def test_retry_runs_the_same_commands_in_the_node_image(win, tmp_path):
    repo = _repo(tmp_path, {"node": "^22.1.0"})
    run = {}
    out, sig = wc.plan_retry(run, [COPYFILE], _svc(), repo)
    cmd = out["run_command"]
    assert out["framework"] == "node_docker" and out["install_command"] is None
    assert cmd.startswith("docker run --rm") and " node:22 sh -c " in cmd
    assert "corepack enable" in cmd and "pnpm install" in cmd and "pnpm start" in cmd and "-p 8308:8308" in cmd
    assert sig.family == "pnpm_store" and run[wc.RETRY_KEY] == "pnpm_store"


def test_undeclared_node_uses_the_local_major(win, tmp_path):
    out, _ = wc.plan_retry({}, [STAT], _svc(), _repo(tmp_path))
    assert " node:24 sh -c " in out["run_command"]


def test_retry_cap_is_one(win, tmp_path):
    repo, run = _repo(tmp_path), {}
    assert wc.plan_retry(run, [COPYFILE], _svc(), repo) is not None
    assert wc.plan_retry(run, [COPYFILE], _svc(), repo) is None


def test_missing_image_tag_means_no_retry_and_no_flag(win, tmp_path, monkeypatch):
    monkeypatch.setattr(node_pm, "docker_node_tag_exists", lambda tag: False)
    run = {}
    assert wc.plan_retry(run, [COPYFILE], _svc(), _repo(tmp_path)) is None
    assert run == {}


# --- regresyon: etkilenmeyen projelerde yerel yol aynen kalir ---
def test_no_signature_no_retry_and_run_untouched(win, tmp_path):
    run = {"status": "x"}
    assert wc.plan_retry(run, ["Server listening", "npm warn deprecated"], _svc(), _repo(tmp_path)) is None
    assert run == {"status": "x"}


def test_not_windows_or_no_docker_keeps_the_local_path(win, tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    monkeypatch.setattr(wc, "_is_windows", lambda: False)
    assert wc.plan_retry({}, [COPYFILE], _svc(), repo) is None
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda n: None)
    assert wc.plan_retry({}, [COPYFILE], _svc(), repo) is None


@pytest.mark.parametrize("svc", [
    _svc(framework="node_docker", run_command="docker run --rm node:22 sh -c 'pnpm start'"),
    _svc(run_command="docker run --rm -p 8308:8308 node:22"),
    _svc(install_command="pip install .", run_command="python app.py", framework="django"),
    _svc(run_command=None),
])
def test_already_container_non_node_or_commandless_services_are_left_alone(win, tmp_path, svc):
    assert wc.plan_retry({}, [COPYFILE], svc, _repo(tmp_path)) is None


# --- routes baglantisi: tek yeniden deneme ---
def _run_state(logs):
    return {"status": StatusEnum.INSTALLING, "logs": list(logs), "port": 8308}


def test_route_helper_retries_once_with_the_container_service(win, tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    seen = []

    async def fake_exec(run_id, req):
        seen.append(req)

    monkeypatch.setattr(routes, "_execute_pipeline", fake_exec)
    routes.active_runs["t225"] = _run_state([COPYFILE])
    stack = type("S", (), {"framework": "node", "install_command": "pnpm install", "run_command": "PORT=8308 pnpm start"})()
    req = RunRequest(repo_url="https://example.invalid/o/r", port=8308)
    try:
        ok = asyncio.run(routes._try_container_retry("t225", req, repo, repo, stack, lambda m: None))
        again = asyncio.run(routes._try_container_retry("t225", req, repo, repo, stack, lambda m: None))
    finally:
        routes.active_runs.pop("t225", None)
    assert ok is True and again is False and len(seen) == 1
    retry = seen[0]
    assert retry.local_path == str(repo) and retry.services[0].run_command.startswith("docker run")
    assert retry.services[0].install_command is None and retry.services[0].port == 8308


def test_route_helper_without_signature_returns_false_and_starts_nothing(win, tmp_path, monkeypatch):
    called = []

    async def fake_exec(run_id, req):
        called.append(1)

    monkeypatch.setattr(routes, "_execute_pipeline", fake_exec)
    routes.active_runs["t225b"] = _run_state(["boom"])
    stack = type("S", (), {"framework": "node", "install_command": "pnpm install", "run_command": "pnpm start"})()
    try:
        ok = asyncio.run(routes._try_container_retry("t225b", RunRequest(port=8308), _repo(tmp_path), tmp_path, stack,
                                                     lambda m: None))
    finally:
        routes.active_runs.pop("t225b", None)
    assert ok is False and called == []
