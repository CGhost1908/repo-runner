"""Fix #108 (Acik is 32): polyglot, detector_langs, ai_planner ve env_manager budamali tarama testleri."""
import os
import subprocess
from pathlib import Path

from backend.services.ai_planner import AIPlanner
from backend.services.detector import StackDetector
from backend.services.env_manager import EnvManager
from backend.services.polyglot import (
    _go_cli_reason,
    _rust_cli_reason,
    infer_app_port,
    infer_go_module_path,
)

PRUNED_DIRS = ("node_modules", "vendor", "bin", "obj", ".venv", "target")


def _wrap_walk_counter(monkeypatch, tracked_names=PRUNED_DIRS):
    """Wrap os.walk to count if any directory in tracked_names is ever entered."""
    tracked = {name.lower() for name in tracked_names}
    entered = []
    real_walk = os.walk

    def counting_walk(top, *args, **kwargs):
        for root, dirs, files in real_walk(top, *args, **kwargs):
            parts_lower = {p.lower() for p in Path(root).parts}
            if parts_lower & tracked:
                entered.append(root)
            yield root, dirs, files

    monkeypatch.setattr(os, "walk", counting_walk)
    return entered


def test_polyglot_infer_app_port_prunes_skip_dirs_and_reads_real_subdir(tmp_path, monkeypatch):
    for d in PRUNED_DIRS:
        sub = tmp_path / d / "nested"
        sub.mkdir(parents=True)
        (sub / "noise.js").write_text("server.listen(9999);\n", encoding="utf-8")

    real_dir = tmp_path / "src"
    real_dir.mkdir()
    (real_dir / "app.py").write_text("app.run(port=5123)\n", encoding="utf-8")

    entered = _wrap_walk_counter(monkeypatch)
    port = infer_app_port(tmp_path)

    assert entered == []
    assert port == 5123


def test_polyglot_detect_go_cli_prunes_skip_dirs_and_keeps_cli_verdict(tmp_path, monkeypatch):
    (tmp_path / "go.mod").write_text(
        "module example.com/mycli\nrequire github.com/spf13/cobra v1.8.0\n",
        encoding="utf-8",
    )
    for d in PRUNED_DIRS:
        sub = tmp_path / d / "pkg"
        sub.mkdir(parents=True)
        (sub / "srv.go").write_text(
            'package pkg\nimport "net/http"\nfunc f() { http.ListenAndServe(":8080", nil) }\n',
            encoding="utf-8",
        )

    cmd_dir = tmp_path / "cmd" / "cli"
    cmd_dir.mkdir(parents=True)
    (cmd_dir / "main.go").write_text("package main\nfunc main() {}\n", encoding="utf-8")

    entered = _wrap_walk_counter(monkeypatch)
    verdict = _go_cli_reason(tmp_path)

    assert entered == []
    assert verdict is not None
    assert "Go CLI" in verdict


def test_polyglot_detect_go_cli_detects_real_subdir_server(tmp_path):
    (tmp_path / "go.mod").write_text(
        "module example.com/mycli\nrequire github.com/spf13/cobra v1.8.0\n",
        encoding="utf-8",
    )
    api_dir = tmp_path / "internal" / "api"
    api_dir.mkdir(parents=True)
    (api_dir / "server.go").write_text(
        'package api\nimport "net/http"\nfunc Serve() { http.ListenAndServe(":8080", nil) }\n',
        encoding="utf-8",
    )

    assert _go_cli_reason(tmp_path) is None


def test_polyglot_infer_go_module_path_prunes_skip_dirs_and_finds_real_subdir(tmp_path, monkeypatch):
    for d in PRUNED_DIRS:
        sub = tmp_path / d / "dep"
        sub.mkdir(parents=True)
        (sub / "dep.go").write_text(
            'package dep // import "example.com/fake-skipped"\n',
            encoding="utf-8",
        )

    pkg_dir = tmp_path / "pkg" / "core"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "core.go").write_text(
        'package core // import "example.com/real-mod"\n',
        encoding="utf-8",
    )

    entered = _wrap_walk_counter(monkeypatch)
    mod_path = infer_go_module_path(tmp_path)

    assert entered == []
    assert mod_path == "example.com/real-mod"


def test_polyglot_detect_rust_cli_prunes_skip_dirs_and_detects_real_server(tmp_path, monkeypatch):
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "mycli"\nversion = "0.1.0"\n[dependencies]\nclap = "4"\n',
        encoding="utf-8",
    )
    for d in PRUNED_DIRS:
        sub = tmp_path / d / "crate"
        sub.mkdir(parents=True)
        (sub / "srv.rs").write_text("fn serve() { HttpServer::new(); }\n", encoding="utf-8")

    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "main.rs").write_text("fn main() {}\n", encoding="utf-8")

    entered = _wrap_walk_counter(monkeypatch)
    verdict = _rust_cli_reason(tmp_path)

    assert entered == []
    assert verdict is not None
    assert "Rust CLI" in verdict

    # Real server file in src/ must clear the CLI verdict
    (src_dir / "server.rs").write_text("fn serve() { HttpServer::new(); }\n", encoding="utf-8")
    assert _rust_cli_reason(tmp_path) is None


def test_detector_langs_analyze_dotnet_prunes_skip_dirs_and_detects_real_subdir(tmp_path, monkeypatch):
    for d in PRUNED_DIRS:
        sub = tmp_path / d / "FakeApp"
        sub.mkdir(parents=True)
        (sub / "FakeApp.csproj").write_text(
            '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>\n',
            encoding="utf-8",
        )

    real_dir = tmp_path / "src" / "WebApp"
    real_dir.mkdir(parents=True)
    (real_dir / "WebApp.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>\n',
        encoding="utf-8",
    )

    entered = _wrap_walk_counter(monkeypatch)
    stack = StackDetector().analyze(tmp_path, port=8000)

    assert entered == []
    assert stack.framework == "dotnet"
    assert stack.entrypoint == "src/WebApp/WebApp.csproj"


def test_detector_langs_analyze_dotnet_preserves_depth_limit_and_docs_fix68(tmp_path):
    # Root Cargo.toml + docs/.../Example.csproj should still trigger Fix #68 note (docs not pruned before check)
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "app"\nversion = "0.1.0"\n',
        encoding="utf-8",
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
    docs_proj = tmp_path / "docs" / "api" / "Example"
    docs_proj.mkdir(parents=True)
    (docs_proj / "Example.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>\n',
        encoding="utf-8",
    )

    detector = StackDetector()
    stack = detector.analyze(tmp_path, port=8000)
    assert stack.framework != "dotnet"
    assert any("Fix #68" in n for n in getattr(detector, "_fix68_notes", []))

    # Depth > 5 (.csproj at 6 relative parts) must still be ignored
    deep_repo = tmp_path / "deep_only"
    deep_proj = deep_repo / "a" / "b" / "c" / "d" / "e"
    deep_proj.mkdir(parents=True)
    (deep_proj / "TooDeep.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>\n',
        encoding="utf-8",
    )
    assert StackDetector().analyze(deep_repo, port=8000).framework != "dotnet"


def test_ai_planner_prunes_skip_dirs_and_detects_real_csproj(tmp_path, monkeypatch):
    for d in PRUNED_DIRS:
        sub = tmp_path / d / "FakeProj"
        sub.mkdir(parents=True)
        (sub / "FakeProj.csproj").write_text("<Project></Project>\n", encoding="utf-8")

    real_dir = tmp_path / "src" / "RealProj"
    real_dir.mkdir(parents=True)
    (real_dir / "RealProj.csproj").write_text("<Project></Project>\n", encoding="utf-8")

    entered = _wrap_walk_counter(monkeypatch)
    stack, _logs = AIPlanner().plan(tmp_path, port=8000)

    assert entered == []
    assert stack.framework == "dotnet"
    assert stack.entrypoint == "src/RealProj/RealProj.csproj"


def test_ai_planner_ignores_only_skipped_csproj_and_falls_back(tmp_path):
    for d in PRUNED_DIRS:
        sub = tmp_path / d / "FakeProj"
        sub.mkdir(parents=True)
        (sub / "FakeProj.csproj").write_text("<Project></Project>\n", encoding="utf-8")

    stack, _logs = AIPlanner().plan(tmp_path, port=8000)
    assert stack.framework != "dotnet"


def test_env_manager_prunes_skip_dirs_and_installs_real_undeclared_import(tmp_path, monkeypatch):
    for d in (*PRUNED_DIRS, "env"):
        sub = tmp_path / d / "mod"
        sub.mkdir(parents=True)
        (sub / "noise.py").write_text("import openai\n", encoding="utf-8")

    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "main.py").write_text("import yaml\n", encoding="utf-8")

    entered = _wrap_walk_counter(monkeypatch, tracked_names=(*PRUNED_DIRS, "env"))

    class _FakeCompleted:
        returncode = 1

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: _FakeCompleted())
    recorded_cmds = []
    mgr = EnvManager()
    monkeypatch.setattr(mgr, "_run_pip_cmd", lambda cmd, *a, **kw: recorded_cmds.append(cmd) or 0)

    mgr._install_undeclared_imports(tmp_path, Path("python"))

    assert entered == []
    assert len(recorded_cmds) == 1
    assert "PyYAML" in recorded_cmds[0]
    assert "openai" not in recorded_cmds[0]
