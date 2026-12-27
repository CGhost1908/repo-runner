import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.config import Settings
from backend.services.detector import StackDetector
from backend.services.env_manager import EnvManager
from backend.services.process_runner import ProcessRunner
from backend.services.repo_manager import RepoManager


# ---------------------------------------------------------------------------
# Fix #4: Streamlit / Gradio entrypoint discovery
# ---------------------------------------------------------------------------


def test_fix4_streamlit_root_preferred_entrypoint(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text("streamlit==1.30.0\n", encoding="utf-8")
    (tmp_path / "Home.py").write_text("import streamlit as st\nst.title('Hi')\n", encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=8501)

    assert info.framework == "streamlit"
    assert info.entrypoint == "Home.py"
    assert info.run_command == "python -m streamlit run Home.py --server.port 8501 --server.headless true"


def test_fix4_streamlit_subdir_custom_import_entrypoint(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text("streamlit\n", encoding="utf-8")
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
    (src_dir / "dashboard.py").write_text("from streamlit import write\nwrite('ok')\n", encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=8502)

    assert info.framework == "streamlit"
    assert info.entrypoint == "src/dashboard.py"
    assert "src/dashboard.py" in (info.run_command or "")


def test_fix4_gradio_root_preferred_entrypoint(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text("gradio>=4.0\n", encoding="utf-8")
    (tmp_path / "demo.py").write_text("import gradio as gr\n", encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=7860)

    assert info.framework == "gradio"
    assert info.entrypoint == "demo.py"
    assert info.run_command == "python demo.py"


def test_fix4_gradio_subdir_custom_import_entrypoint(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text("gradio\n", encoding="utf-8")
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "ui.py").write_text("from gradio import Blocks\n", encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=7860)

    assert info.framework == "gradio"
    assert info.entrypoint == "app/ui.py"
    assert info.run_command == "python app/ui.py"


# ---------------------------------------------------------------------------
# Fix #5: stdin=subprocess.DEVNULL & non-interactive/headless defaults
# ---------------------------------------------------------------------------


def test_fix5_process_runner_start_passes_stdin_devnull_and_headless_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    captured: list[tuple[list[str], dict]] = []

    class FakePopen:
        pid = 12345
        stdout = None

        def poll(self):
            return None

    def fake_popen(cmd, **kwargs):
        captured.append((cmd, kwargs))
        return FakePopen()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    runner = ProcessRunner()
    runner.start("run-fix5", ["python", "app.py"], tmp_path)

    assert len(captured) == 1
    _, kwargs = captured[0]
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["env"]["COREPACK_ENABLE_DOWNLOAD_PROMPT"] == "0"


def test_fix5_env_manager_run_pip_cmd_passes_stdin_devnull(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    captured: list[tuple[list[str], dict]] = []

    class FakePopen:
        pid = 23456
        stdout = None
        returncode = 0

        def poll(self):
            return 0

        def wait(self):
            return 0

    def fake_popen(cmd, **kwargs):
        captured.append((cmd, kwargs))
        return FakePopen()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    mgr = EnvManager()
    rc = mgr._run_pip_cmd(["uv", "pip", "install", "flask"], tmp_path)

    assert rc == 0
    assert len(captured) == 1
    _, kwargs = captured[0]
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["env"]["COREPACK_ENABLE_DOWNLOAD_PROMPT"] == "0"


def test_fix5_streamlit_command_includes_headless_flag(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text("streamlit\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("import streamlit as st\n", encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=8505)

    assert info.framework == "streamlit"
    assert "--server.headless true" in (info.run_command or "")


# ---------------------------------------------------------------------------
# Fix #6: Prevent foreign PWD / INIT_CWD leakage into child env
# ---------------------------------------------------------------------------


def test_fix6_process_runner_start_overrides_foreign_pwd_and_drops_init_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    captured: list[dict] = []

    class FakePopen:
        pid = 34567
        stdout = None

        def poll(self):
            return None

    def fake_popen(_cmd, **kwargs):
        captured.append(kwargs)
        return FakePopen()

    monkeypatch.setenv("PWD", "/foreign/repo-runner-root")
    monkeypatch.setenv("INIT_CWD", "/foreign/init-cwd")
    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    target_cwd = tmp_path / "target_app"
    target_cwd.mkdir()
    ProcessRunner().start("run-fix6", ["python", "main.py"], target_cwd)

    assert len(captured) == 1
    child_env = captured[0]["env"]
    assert child_env["PWD"] == str(target_cwd)
    assert "INIT_CWD" not in child_env


def test_fix6_env_manager_run_pip_cmd_overrides_foreign_pwd_and_drops_init_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    captured: list[dict] = []

    class FakePopen:
        pid = 45678
        stdout = None
        returncode = 0

        def poll(self):
            return 0

        def wait(self):
            return 0

    def fake_popen(_cmd, **kwargs):
        captured.append(kwargs)
        return FakePopen()

    monkeypatch.setenv("PWD", "/foreign/repo-runner-root")
    monkeypatch.setenv("INIT_CWD", "/foreign/init-cwd")
    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    repo_dir = tmp_path / "my_repo"
    repo_dir.mkdir()
    mgr = EnvManager()
    mgr._run_pip_cmd(["uv", "pip", "install", "-r", "requirements.txt"], repo_dir)

    assert len(captured) == 1
    child_env = captured[0]["env"]
    assert child_env["PWD"] == str(repo_dir)
    assert "INIT_CWD" not in child_env


# ---------------------------------------------------------------------------
# Fix #8: Runtime port discovery (process tree + TCP listeners + health fallback)
# ---------------------------------------------------------------------------


def test_fix8_discover_listening_ports_filters_unrelated_pids_and_protected(monkeypatch: pytest.MonkeyPatch):
    runner = ProcessRunner()
    runner._processes["r1"] = SimpleNamespace(pid=1000, poll=lambda: None)

    monkeypatch.setattr(runner, "_descendant_pids", lambda root: {1000, 1001})
    monkeypatch.setattr(
        runner,
        "_scan_all_tcp_listeners",
        lambda: {
            4000: [{"pid": 1001, "process_name": "app.exe", "address": "0.0.0.0:4000"}],
            7099: [{"pid": 1001, "process_name": "uvicorn.exe", "address": "127.0.0.1:7099"}],
            9123: [{"pid": 9999, "process_name": "other.exe", "address": "127.0.0.1:9123"}],
        },
    )

    ports = runner.discover_listening_ports("r1")

    assert ports == [4000]


def test_fix8_discover_listening_ports_returns_empty_when_process_exited():
    runner = ProcessRunner()
    runner._processes["r-dead"] = SimpleNamespace(pid=1000, poll=lambda: 0)

    assert runner.discover_listening_ports("r-dead") == []
    assert runner.discover_listening_ports("missing") == []


def test_fix8_scan_all_tcp_listeners_parses_listening_and_ignores_invalid_rows(monkeypatch: pytest.MonkeyPatch):
    runner = ProcessRunner()
    fake_netstat = "\n".join(
        [
            "  TCP    0.0.0.0:4000           0.0.0.0:0              LISTENING       1234",
            "  TCP    127.0.0.1:5555         127.0.0.1:50123        ESTABLISHED     1234",
            "  TCP    0.0.0.0:80             0.0.0.0:0              LISTENING       0",
            "  TCP    127.0.0.1:6666         127.0.0.1:50124        TIME_WAIT       1234",
        ]
    )

    monkeypatch.setattr("backend.services.process_runner.os.name", "nt")
    monkeypatch.setattr(runner, "_get_process_names", lambda: {1234: "server.exe"})
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout=fake_netstat, returncode=0),
    )

    port_map = runner._scan_all_tcp_listeners()

    assert list(port_map.keys()) == [4000]
    assert port_map[4000][0]["pid"] == 1234


@pytest.mark.asyncio
async def test_fix8_health_with_port_discovery_switches_to_discovered_port(monkeypatch: pytest.MonkeyPatch):
    logs: list[str] = []

    class FakeRunner:
        async def check_health(self, port: int, timeout_seconds: float = 5.0, run_id=None) -> bool:
            return port == 4000

        def discover_listening_ports(self, run_id: str) -> list[int]:
            return [8000, 4000]

    monkeypatch.setattr(routes, "process_runner", FakeRunner())

    ok, actual_port = await routes._health_with_port_discovery(8000, "run-fix8", 1.0, logs.append)

    assert ok is True
    assert actual_port == 4000
    assert any("[PORT]" in line and ":4000" in line for line in logs)


# ---------------------------------------------------------------------------
# Fix #21: Git submodule flags during RepoManager clone
# ---------------------------------------------------------------------------


def test_fix21_repo_manager_clone_passes_recurse_and_shallow_submodules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    mgr = RepoManager(Settings(workspace_dir=tmp_path))
    target = mgr._clone_repo("https://github.com/trans-archive/jyosei-guide")

    assert target == tmp_path / "jyosei-guide"
    assert len(calls) == 1
    cmd = calls[0]
    assert cmd[:2] == ["git", "clone"]
    assert "--recurse-submodules" in cmd
    assert "--shallow-submodules" in cmd


def test_fix21_repo_manager_reuses_existing_git_repo_without_reclone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    existing = tmp_path / "jyosei-guide"
    (existing / ".git" / "objects").mkdir(parents=True)

    def fail_run(*_args, **_kwargs):
        raise AssertionError("subprocess.run should not be called when .git already exists")

    monkeypatch.setattr(subprocess, "run", fail_run)

    mgr = RepoManager(Settings(workspace_dir=tmp_path))
    target = mgr._clone_repo("https://github.com/trans-archive/jyosei-guide")

    assert target == existing
