"""Fix #269: bare `nx serve` takes the literal serve port of the Nx default project (or the single serve project)."""
import json
from pathlib import Path

from backend.services.detector import StackDetector


def _repo(tmp_path: Path, script="nx serve", nx=None, projects=None, extra_pkg=None):
    pkg = {"name": "w", "scripts": {"start": script, "dev": script}, "devDependencies": {"nx": "^20"}, **(extra_pkg or {})}
    (tmp_path / "package.json").write_text(json.dumps(pkg), encoding="utf-8")
    (tmp_path / "nx.json").write_text(json.dumps(nx if nx is not None else {"defaultProject": "analog-app"}), encoding="utf-8")
    for folder, proj in (projects or {"analog-app": {"name": "analog-app", "targets": {"serve": {"options": {"port": 43000}}}}}).items():
        d = tmp_path / "apps" / folder
        d.mkdir(parents=True)
        (d / "project.json").write_text(json.dumps(proj), encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8301)


def _serve(port):
    return {"targets": {"serve": {"options": {"port": port}}}}


def test_default_project_literal_port_is_service_port(tmp_path):  # analogjs/analog
    info = _repo(tmp_path)
    assert [s["port"] for s in info.services] == [43000]
    assert info.run_command.startswith("PORT=43000 ")


def test_single_serve_project_without_default_project(tmp_path):
    info = _repo(tmp_path, nx={}, projects={"web": {"name": "web", **_serve(4300)}})
    assert [s["port"] for s in info.services] == [4300]


def test_ambiguous_candidates_keep_requested_port(tmp_path):
    projects = {"a": {"name": "a", **_serve(4300)}, "b": {"name": "b", **_serve(4400)}}
    assert [s["port"] for s in _repo(tmp_path, nx={}, projects=projects).services] == [8301]


def test_out_of_range_or_non_integer_port_is_ignored(tmp_path):
    for port in (80, "4300", True, None):
        d = tmp_path / str(port)
        d.mkdir()
        info = _repo(d, projects={"analog-app": {"name": "analog-app", **_serve(port)}})
        assert [s["port"] for s in info.services] == [8301], port


def test_explicit_port_flag_or_named_project_is_unchanged(tmp_path):
    (tmp_path / "x").mkdir()
    assert [s["port"] for s in _repo(tmp_path / "x", script="nx serve --port 4999").services] == [4999]
    (tmp_path / "y").mkdir()
    assert [s["port"] for s in _repo(tmp_path / "y", script="nx serve analog-app").services] == [8301]


def test_non_nx_script_is_unchanged(tmp_path):
    info = _repo(tmp_path, script="vite dev", extra_pkg={"devDependencies": {"vite": "^5"}})
    assert [s["port"] for s in info.services] == [8301]
