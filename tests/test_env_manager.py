from pathlib import Path
import time

import pytest

from backend.services import env_manager as env_manager_module
from backend.services.env_manager import EnvManager

def test_venv_paths(tmp_path):
    manager = EnvManager()
    python_bin = manager.get_python_bin(tmp_path)
    assert python_bin.parent.name.lower() in ["scripts", "bin"]
    assert "python" in python_bin.name.lower()

def test_pip_install_command_structure(tmp_path, monkeypatch):
    manager = EnvManager()
    # Mock create_venv
    monkeypatch.setattr(manager, "create_venv", lambda repo_dir, log_cb, run_id: Path("fake_python.exe"))
    # Mock get_python_bin
    fake_py = tmp_path / "python.exe"
    fake_py.write_text("", encoding="utf-8")
    monkeypatch.setattr(manager, "get_python_bin", lambda repo_dir: fake_py)

    captured_cmds = []
    def mock_run_pip(cmd, repo_dir, log_cb, run_id):
        captured_cmds.append(cmd)
        return 0

    monkeypatch.setattr(manager, "_run_pip_cmd", mock_run_pip)

    success = manager.install_dependencies(tmp_path, "pip install -r requirements.txt")
    assert success is True
    assert len(captured_cmds) == 1
    cmd = captured_cmds[0]
    # Check that pip is immediately followed by install, NOT --progress-bar
    pip_idx = cmd.index("pip")
    install_idx = cmd.index("install")
    prog_idx = cmd.index("--progress-bar")
    assert install_idx == pip_idx + 1
    assert prog_idx > install_idx


def test_dotnet_install_command_does_not_use_python_venv(tmp_path, monkeypatch):
    manager = EnvManager()
    venv_called = False

    def fail_if_venv(*args, **kwargs):
        nonlocal venv_called
        venv_called = True
        raise AssertionError("create_venv should not be called for dotnet commands")

    monkeypatch.setattr(manager, "create_venv", fail_if_venv)
    monkeypatch.setattr(manager, "_ensure_dotnet_global_json_rollforward", lambda repo_dir, log_cb: None)

    captured_cmds = []
    def mock_run_cmd(cmd, repo_dir, log_cb, run_id=""):
        captured_cmds.append(cmd)
        return 0

    monkeypatch.setattr(manager, "_run_pip_cmd", mock_run_cmd)

    success = manager.install_dependencies(tmp_path, "dotnet build")
    assert success is True
    assert venv_called is False
    assert len(captured_cmds) == 1
    assert captured_cmds[0][0] == "dotnet"
    assert "build" in captured_cmds[0]


def test_install_undeclared_imports_ignores_ancestor_skip_dirs_and_skips_internal(tmp_path, monkeypatch):
    manager = EnvManager()
    repo = tmp_path / "env" / "repo"
    repo.mkdir(parents=True)
    (repo / "app.py").write_text("import yaml\n", encoding="utf-8")

    for skip, mod in (("node_modules", "jwt"), (".venv", "dotenv"), ("tests", "PIL")):
        d = repo / skip
        d.mkdir()
        (d / "ignored.py").write_text(f"import {mod}\n", encoding="utf-8")

    class _FailImport:
        returncode = 1

    monkeypatch.setattr("backend.services.env_manager.subprocess.run", lambda *a, **kw: _FailImport())

    captured_cmds = []

    def mock_run_pip(cmd, repo_dir, log_cb, run_id=""):
        captured_cmds.append(cmd)
        return 0

    monkeypatch.setattr(manager, "_run_pip_cmd", mock_run_pip)

    manager._install_undeclared_imports(repo, tmp_path / "python.exe")

    assert len(captured_cmds) == 1
    cmd = captured_cmds[0]
    assert "PyYAML" in cmd
    for ignored_pkg in ("PyJWT", "python-dotenv", "Pillow"):
        assert ignored_pkg not in cmd



# ---------------------------------------------------------------------------
# 1. pick_python_version
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("filename", "content", "expected"),
    [
        (".python-version", "3.11.4\n", "3.11"),
        ("runtime.txt", "python-3.10.12\n", "3.10"),
    ],
)
def test_pick_python_version_from_pin_files(tmp_path, monkeypatch, filename, content, expected):
    (tmp_path / filename).write_text(content, encoding="utf-8")
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda _d: "2024-01-01"))
    assert EnvManager().pick_python_version(tmp_path) == expected


@pytest.mark.parametrize(
    ("commit_date", "expected"),
    [
        ("2018-06-15", "3.8"),
        ("2021-05-01", "3.9"),
        ("2024-03-10", "3.12"),
        ("2026-01-20", None),
    ],
)
def test_pick_python_version_skips_old_pin_and_maps_commit_year(tmp_path, monkeypatch, commit_date, expected):
    (tmp_path / ".python-version").write_text("3.7.9\n", encoding="utf-8")
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda _d: commit_date))
    assert EnvManager().pick_python_version(tmp_path) == expected


def test_pick_python_version_returns_none_without_commit_date(tmp_path, monkeypatch):
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda _d: None))
    assert EnvManager().pick_python_version(tmp_path) is None


# ---------------------------------------------------------------------------
# 2. has_unpinned_requirements
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("flask==2.3.3\n# comment\n-r base.txt\nmypkg @ https://example.com/pkg.whl\n", False),
        ("flask==2.3.3\nuvicorn>=0.20\n", True),
        (None, False),
    ],
)
def test_has_unpinned_requirements_variants(tmp_path, content, expected):
    req_file = tmp_path / "requirements.txt"
    if content is not None:
        req_file.write_text(content, encoding="utf-8")
    assert EnvManager.has_unpinned_requirements(req_file) is expected


# ---------------------------------------------------------------------------
# 3. _try_temporal_install
# ---------------------------------------------------------------------------


def test_temporal_install_returns_false_without_uv(tmp_path, monkeypatch):
    (tmp_path / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
    monkeypatch.setattr(env_manager_module.shutil, "which", lambda _name: None)
    mgr = EnvManager()
    called = []
    monkeypatch.setattr(mgr, "_run_pip_cmd", lambda *a, **k: called.append(a) or 0)

    assert mgr._try_temporal_install(tmp_path, tmp_path / "py", "pip install -r requirements.txt", None, "r1") is False
    assert called == []


def test_temporal_install_returns_false_when_all_pinned(tmp_path, monkeypatch):
    (tmp_path / "requirements.txt").write_text("fastapi==0.100.0\n", encoding="utf-8")
    monkeypatch.setattr(env_manager_module.shutil, "which", lambda _name: "/usr/bin/uv")
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda _d: "2022-01-15"))
    mgr = EnvManager()
    called = []
    monkeypatch.setattr(mgr, "_run_pip_cmd", lambda *a, **k: called.append(a) or 0)

    assert mgr._try_temporal_install(tmp_path, tmp_path / "py", "pip install -r requirements.txt", None, "r1") is False
    assert called == []


def test_temporal_install_returns_false_when_commit_is_recent(tmp_path, monkeypatch):
    (tmp_path / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
    monkeypatch.setattr(env_manager_module.shutil, "which", lambda _name: "/usr/bin/uv")
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda _d: "2026-12-01"))
    fixed_now = time.mktime(time.strptime("2026-12-08", "%Y-%m-%d"))
    monkeypatch.setattr(env_manager_module.time, "time", lambda: fixed_now)

    mgr = EnvManager()
    called = []
    monkeypatch.setattr(mgr, "_run_pip_cmd", lambda *a, **k: called.append(a) or 0)

    assert mgr._try_temporal_install(tmp_path, tmp_path / "py", "pip install -r requirements.txt", None, "r1") is False
    assert called == []


@pytest.mark.parametrize(("rc", "expected"), [(0, True), (1, False)])
def test_temporal_install_calls_uv_with_exclude_newer_and_maps_rc(tmp_path, monkeypatch, rc, expected):
    (tmp_path / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
    monkeypatch.setattr(env_manager_module.shutil, "which", lambda _name: "/usr/bin/uv")
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda _d: "2023-05-10"))
    fixed_now = time.mktime(time.strptime("2026-12-08", "%Y-%m-%d"))
    monkeypatch.setattr(env_manager_module.time, "time", lambda: fixed_now)

    mgr = EnvManager()
    captured = []

    def fake_run(cmd, repo_dir, log_cb, run_id=""):
        captured.append(cmd)
        return rc

    monkeypatch.setattr(mgr, "_run_pip_cmd", fake_run)
    py_bin = tmp_path / "python.exe"
    logs = []
    ok = mgr._try_temporal_install(tmp_path, py_bin, "pip install -r requirements.txt", logs.append, "r1")

    assert ok is expected
    assert captured == [
        ["uv", "pip", "install", "--python", str(py_bin), "-r", "requirements.txt", "--exclude-newer", "2023-05-10T23:59:59Z"]
    ]


# ---------------------------------------------------------------------------
# 4. install_dependencies routing & 3-stage pip fallback
# ---------------------------------------------------------------------------


def test_install_dependencies_empty_command_returns_true(tmp_path, monkeypatch):
    mgr = EnvManager()
    monkeypatch.setattr(mgr, "_run_pip_cmd", lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not run")))
    monkeypatch.setattr(mgr, "create_venv", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no venv")))
    assert mgr.install_dependencies(tmp_path, "   ") is True


def test_install_dependencies_node_uses_resolve_node_cmd_without_venv(tmp_path, monkeypatch):
    mgr = EnvManager()
    monkeypatch.setattr(mgr, "create_venv", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no venv")))
    monkeypatch.setattr(env_manager_module, "resolve_node_cmd", lambda toks: ["npm.cmd", *toks[1:]])
    captured = []
    monkeypatch.setattr(mgr, "_run_pip_cmd", lambda cmd, repo_dir, log_cb, run_id="": captured.append(cmd) or 0)

    assert mgr.install_dependencies(tmp_path, "npm install") is True
    assert captured == [["npm.cmd", "install"]]


def test_install_dependencies_dotnet_build_adds_flags_and_retries_single_process(tmp_path, monkeypatch):
    mgr = EnvManager()
    monkeypatch.setattr(mgr, "_ensure_dotnet_global_json_rollforward", lambda repo_dir, log_cb: None)
    monkeypatch.setattr(env_manager_module.time, "sleep", lambda _s: None)

    captured = []
    rcs = iter([1, 0])

    def fake_run(cmd, repo_dir, log_cb, run_id=""):
        captured.append(cmd)
        return next(rcs)

    monkeypatch.setattr(mgr, "_run_pip_cmd", fake_run)
    logs = []
    assert mgr.install_dependencies(tmp_path, "dotnet build", log_cb=logs.append) is True
    assert len(captured) == 2
    assert captured[0] == ["dotnet", "build", "--nologo", "--disable-parallel"]
    assert captured[1] == ["dotnet", "build", "--nologo", "--disable-parallel", "-m:1"]


def test_install_dependencies_docker_returns_false_when_daemon_unavailable(tmp_path, monkeypatch):
    mgr = EnvManager()
    monkeypatch.setattr(mgr, "ensure_docker_daemon", lambda _cb=None: False)
    monkeypatch.setattr(mgr, "_run_pip_cmd", lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not run")))

    assert mgr.install_dependencies(tmp_path, "docker build -t app .") is False


def test_install_dependencies_native_cargo_runs_without_venv(tmp_path, monkeypatch):
    mgr = EnvManager()
    monkeypatch.setattr(mgr, "create_venv", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no venv")))
    captured = []
    monkeypatch.setattr(mgr, "_run_pip_cmd", lambda cmd, repo_dir, log_cb, run_id="": captured.append(cmd) or 0)

    assert mgr.install_dependencies(tmp_path, "cargo build") is True
    assert captured == [["cargo", "build"]]


def test_install_dependencies_pip_normal_fallback_when_temporal_fails(tmp_path, monkeypatch):
    mgr = EnvManager()
    py_bin = tmp_path / "python.exe"
    py_bin.write_text("", encoding="utf-8")
    monkeypatch.setattr(mgr, "get_python_bin", lambda _d: py_bin)
    monkeypatch.setattr(mgr, "_try_temporal_install", lambda *a, **k: False)
    undeclared_calls = []
    ollama_calls = []
    monkeypatch.setattr(mgr, "_install_undeclared_imports", lambda *a, **k: undeclared_calls.append(True))
    monkeypatch.setattr(mgr, "ensure_ollama_service", lambda *a, **k: ollama_calls.append(True))

    captured = []
    monkeypatch.setattr(mgr, "_run_pip_cmd", lambda cmd, repo_dir, log_cb, run_id="": captured.append(cmd) or 0)

    assert mgr.install_dependencies(tmp_path, "pip install -r requirements.txt") is True
    assert captured == [[str(py_bin), "-m", "pip", "install", "--progress-bar", "off", "-r", "requirements.txt"]]
    assert undeclared_calls == [True]
    assert ollama_calls == [True]


@pytest.mark.parametrize(("stage3_rcs", "expected"), [([1, 0], True), ([1, 1], False)])
def test_install_dependencies_pip_falls_back_through_stage2_and_stage3(tmp_path, monkeypatch, stage3_rcs, expected):
    (tmp_path / "requirements.txt").write_text("flask==2.0.0\n# comment\n-r extra.txt\nfastapi>=0.90\n", encoding="utf-8")
    mgr = EnvManager()
    py_bin = tmp_path / "python.exe"
    py_bin.write_text("", encoding="utf-8")
    monkeypatch.setattr(mgr, "get_python_bin", lambda _d: py_bin)
    monkeypatch.setattr(mgr, "_try_temporal_install", lambda *a, **k: False)
    monkeypatch.setattr(mgr, "_install_undeclared_imports", lambda *a, **k: None)
    monkeypatch.setattr(mgr, "ensure_ollama_service", lambda *a, **k: None)

    captured = []
    rcs = iter([1, 1, *stage3_rcs])  # normal pip fail, stage 2 fail, stage 3 per-pkg

    def fake_run(cmd, repo_dir, log_cb, run_id=""):
        captured.append(cmd)
        return next(rcs)

    monkeypatch.setattr(mgr, "_run_pip_cmd", fake_run)
    assert mgr.install_dependencies(tmp_path, "pip install -r requirements.txt") is expected
    assert len(captured) == 4
    assert "--prefer-binary" in captured[1] and captured[1][-2:] == ["flask", "fastapi"]
    assert captured[2][-2:] == ["--prefer-binary", "flask"]
    assert captured[3][-2:] == ["--prefer-binary", "fastapi"]


# ---------------------------------------------------------------------------
# 5. pip3 / python -m pip command shape (Fix #93, Acik is 27 kapandi)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "install_cmd",
    [
        "pip3 install -r requirements.txt",
        "python -m pip install -r requirements.txt",
    ],
)
def test_install_dependencies_pip3_and_python_m_pip_command_shape(tmp_path, monkeypatch, install_cmd):
    mgr = EnvManager()
    py_bin = tmp_path / "python.exe"
    py_bin.write_text("", encoding="utf-8")
    monkeypatch.setattr(mgr, "get_python_bin", lambda _d: py_bin)
    monkeypatch.setattr(mgr, "_try_temporal_install", lambda *a, **k: False)
    monkeypatch.setattr(mgr, "_install_undeclared_imports", lambda *a, **k: None)
    monkeypatch.setattr(mgr, "ensure_ollama_service", lambda *a, **k: None)

    captured = []
    monkeypatch.setattr(mgr, "_run_pip_cmd", lambda cmd, repo_dir, log_cb, run_id="": captured.append(cmd) or 0)

    assert mgr.install_dependencies(tmp_path, install_cmd) is True
    assert captured == [[str(py_bin), "-m", "pip", "install", "--progress-bar", "off", "-r", "requirements.txt"]]


@pytest.mark.parametrize(
    ("install_cmd", "expected_builder"),
    [
        (
            "python3 -m pip install -r requirements.txt",
            lambda py_bin: [str(py_bin), "-m", "pip", "install", "--progress-bar", "off", "-r", "requirements.txt"],
        ),
        (
            "py -m pip3 install -e .",
            lambda py_bin: [str(py_bin), "-m", "pip", "install", "--progress-bar", "off", "-e", "."],
        ),
        (
            "python setup.py develop",
            lambda py_bin: [str(py_bin), "setup.py", "develop"],
        ),
        (
            "pip install --progress-bar off -r requirements.txt",
            lambda py_bin: [str(py_bin), "-m", "pip", "install", "--progress-bar", "off", "-r", "requirements.txt"],
        ),
        (
            "pip3 install --upgrade pip",
            lambda py_bin: [str(py_bin), "-m", "pip", "install", "--progress-bar", "off", "--upgrade", "pip"],
        ),
        (
            "uv pip install -r requirements.txt",
            lambda _py_bin: ["uv", "pip", "install", "-r", "requirements.txt"],
        ),
        (
            "poetry install",
            lambda py_bin: [str(py_bin), "-m", "poetry", "install"],
        ),
    ],
)
def test_install_dependencies_python_venv_command_edge_cases(tmp_path, monkeypatch, install_cmd, expected_builder):
    mgr = EnvManager()
    py_bin = tmp_path / "python.exe"
    py_bin.write_text("", encoding="utf-8")
    monkeypatch.setattr(mgr, "get_python_bin", lambda _d: py_bin)
    monkeypatch.setattr(mgr, "_try_temporal_install", lambda *a, **k: False)
    monkeypatch.setattr(mgr, "_install_undeclared_imports", lambda *a, **k: None)
    monkeypatch.setattr(mgr, "ensure_ollama_service", lambda *a, **k: None)

    captured = []
    monkeypatch.setattr(mgr, "_run_pip_cmd", lambda cmd, repo_dir, log_cb, run_id="": captured.append(cmd) or 0)

    assert mgr.install_dependencies(tmp_path, install_cmd) is True
    assert captured == [expected_builder(py_bin)]


# ---------------------------------------------------------------------------
# 6. _normalize_requirements_encoding
# ---------------------------------------------------------------------------


def test_normalize_requirements_encoding_converts_utf16_le_bom_to_utf8(tmp_path):
    req = tmp_path / "requirements.txt"
    req.write_bytes(b"\xff\xfe" + "flask==2.0.0\n".encode("utf-16-le"))
    logs = []

    EnvManager._normalize_requirements_encoding(tmp_path, "pip install -r requirements.txt", logs.append)

    raw = req.read_bytes()
    assert not raw.startswith((b"\xff\xfe", b"\xfe\xff"))
    assert req.read_text(encoding="utf-8") == "flask==2.0.0\n"
    assert any("Converted UTF-16" in line for line in logs)


# ---------------------------------------------------------------------------
# 7. stop(run_id)
# ---------------------------------------------------------------------------


def test_stop_terminates_active_proc_and_removes_from_registry():
    class FakeProc:
        def __init__(self):
            self.terminated = False
            self.waited = None

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

        def wait(self, timeout=None):
            self.waited = timeout
            return 0

    mgr = EnvManager()
    proc = FakeProc()
    mgr._active_procs["run-42"] = proc

    assert mgr.stop("run-42") is True
    assert proc.terminated is True
    assert proc.waited == 2
    assert "run-42" not in mgr._active_procs


def test_stop_returns_false_for_unknown_run_id():
    mgr = EnvManager()
    assert mgr.stop("unknown-run") is False
