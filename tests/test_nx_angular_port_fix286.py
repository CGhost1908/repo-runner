"""Fix #286: Angular-based Nx workspaces (npm start -- --host ... --port N) still take the Nx default project's serve port."""
import json
from pathlib import Path

from backend.services.detector import StackDetector


def _repo(tmp_path: Path, script="nx serve", deps=None, port=43000):
    pkg = {"name": "w", "scripts": {"start": script}, "devDependencies": {"nx": "^20"}, "dependencies": deps if deps is not None else {"@angular/core": "^19"}}
    (tmp_path / "package.json").write_text(json.dumps(pkg), encoding="utf-8")
    (tmp_path / "nx.json").write_text(json.dumps({"defaultProject": "app"}), encoding="utf-8")
    d = tmp_path / "apps" / "app"
    d.mkdir(parents=True)
    (d / "project.json").write_text(json.dumps({"name": "app", "targets": {"serve": {"options": {"port": port}}}}), encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8301)


def test_angular_nx_workspace_uses_project_serve_port(tmp_path):  # analogjs/analog (pnpm start -> nx serve)
    info = _repo(tmp_path)
    assert [s["port"] for s in info.services] == [43000]
    assert "PORT=43000" in info.run_command


def test_angular_nx_workspace_without_literal_port_keeps_requested_port(tmp_path):
    info = _repo(tmp_path, port=80)
    assert [s["port"] for s in info.services] == [8301]


def test_angular_non_nx_script_is_unchanged(tmp_path):
    info = _repo(tmp_path, script="ng serve")
    assert [s["port"] for s in info.services] == [8301]
    assert "43000" not in info.run_command
