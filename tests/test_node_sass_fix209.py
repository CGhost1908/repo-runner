"""Fix #209: node-sass kurulu projede yerel Node desteklenen araligin disindaysa node:<N> konteyner yolu.

jgthms/css-reference (node-sass ^3.11.3) ve jgthms/html-reference (^4.12.0): yerel Node 24, binding yok,
node-gyp python2 ister. tmp_path kullanilir; surec, Docker ve ag sahte.
"""
import json

import pytest

from backend.services import node_pm
from backend.services.detector import StackDetector, StackInfo


def _pkg(tmp_path, spec, section="devDependencies", extra=None):
    data = {"name": "x", section: {"node-sass": spec}, "scripts": {"start": "node-sass -w a b"}}
    data.update(extra or {})
    (tmp_path / "package.json").write_text(json.dumps(data), encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("spec,top", [
    ("^3.11.3", 6), ("3.0.0", 5), ("~3.8.1", 6), ("^4.0.0", 6), ("^4.5.3", 8), ("4.9.0", 10), ("^4.12.0", 12),
    ("~4.13.1", 13), ("^4.14.1", 14), ("^5.0.0", 15), ("6.0.1", 16), ("^7.0.3", 17), ("^8.0.0", 18), ("^9.0.0", 20),
    ("v4.12.0", 12), ("=4.12.0", 12), ("^4.12", 12), ("4.12.0-beta.1", 12),
])
def test_version_table(tmp_path, spec, top):
    assert node_pm.node_sass_max_node(_pkg(tmp_path, spec)) == top


@pytest.mark.parametrize("spec", [">=4", "*", "latest", "^3 || ^4", "git+https://x/y.git", "npm:sass@1", "^2.1.1", "", 5])
def test_unmapped_specs(tmp_path, spec):
    assert node_pm.node_sass_max_node(_pkg(tmp_path, spec)) is None


@pytest.mark.parametrize("section", ["dependencies", "devDependencies", "optionalDependencies"])
def test_all_dependency_sections(tmp_path, section):
    assert node_pm.node_sass_max_node(_pkg(tmp_path, "^4.12.0", section)) == 12


def test_no_node_sass_or_bad_package_json(tmp_path):
    assert node_pm.node_sass_max_node(tmp_path) is None
    (tmp_path / "package.json").write_text("{bozuk", encoding="utf-8")
    assert node_pm.node_sass_max_node(tmp_path) is None
    (tmp_path / "package.json").write_text("[]", encoding="utf-8")
    assert node_pm.node_sass_max_node(tmp_path) is None
    (tmp_path / "package.json").write_text(json.dumps({"devDependencies": {"sass": "^1.0.0"}}), encoding="utf-8")
    assert node_pm.node_sass_max_node(tmp_path) is None


def test_container_major_only_when_native_is_newer(tmp_path):
    _pkg(tmp_path, "^4.12.0")
    assert node_pm.node_sass_container_major(tmp_path, 24) == 12
    assert node_pm.node_sass_container_major(tmp_path, 13) == 12
    assert node_pm.node_sass_container_major(tmp_path, 12) is None
    assert node_pm.node_sass_container_major(tmp_path, 10) is None
    assert node_pm.node_sass_container_major(tmp_path, None) is None


def test_tag_exists_uses_read_only_manifest_inspect(monkeypatch):
    import subprocess
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(node_pm.shutil, "which", lambda n: "docker")
    monkeypatch.setattr(subprocess, "run", fake_run)
    assert node_pm.docker_node_tag_exists("12") is True
    assert calls == [["docker", "manifest", "inspect", "node:12"]]


def test_tag_missing_or_docker_absent(monkeypatch):
    import subprocess
    monkeypatch.setattr(node_pm.shutil, "which", lambda n: None)
    assert node_pm.docker_node_tag_exists("12") is False
    monkeypatch.setattr(node_pm.shutil, "which", lambda n: "docker")
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 1, b"", b"no such manifest"))
    assert node_pm.docker_node_tag_exists("99") is False

    def boom(argv, **kw):
        raise subprocess.TimeoutExpired(argv, 30)
    monkeypatch.setattr(subprocess, "run", boom)
    assert node_pm.docker_node_tag_exists("12") is False


def _info(command="npm start"):
    svc = {"id": "web", "framework": "node", "working_dir": ".", "port": 8308,
           "install_command": "npm install", "run_command": f"PORT=8308 {command}"}
    return StackInfo(framework="node", is_standard=True, install_command="npm install", run_command=svc["run_command"],
                     has_dockerfile=False, detected_files=[], services=[svc], env_vars=[])


def _patch(monkeypatch, native=24, docker_tag=True, date=None):
    from backend.services.env_manager import EnvManager
    monkeypatch.setattr(node_pm, "native_node_major", lambda: native)
    monkeypatch.setattr(node_pm, "docker_node_tag_exists", lambda tag: docker_tag)
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda d: date))


def test_detector_containerizes_css_reference_shape(tmp_path, monkeypatch):
    _pkg(tmp_path, "^3.11.3")
    _patch(monkeypatch, date="2026-09-19")  # son commit yeni: yil tablosu (NODE_BY_YEAR) devre disi
    out = StackDetector()._apply_node_era(_info(), tmp_path)
    cmd = out.run_command
    assert out.framework == "node_docker"
    assert " node:6 sh -c " in cmd and "-p 8308:8308" in cmd
    assert "npm install" in cmd and "npm start" in cmd
    assert out.services[0]["install_command"] is None


def test_detector_html_reference_shape_uses_node12(tmp_path, monkeypatch):
    _pkg(tmp_path, "^4.12.0")
    _patch(monkeypatch, date="2026-09-21")
    assert " node:12 sh -c " in StackDetector()._apply_node_era(_info(), tmp_path).run_command


@pytest.mark.parametrize("kw", [{"native": 12}, {"native": 10}, {"docker_tag": False}])
def test_command_unchanged_when_not_triggered(tmp_path, monkeypatch, kw):
    _pkg(tmp_path, "^4.12.0")
    _patch(monkeypatch, date="2026-09-21", **kw)
    out = StackDetector()._apply_node_era(_info(), tmp_path)
    assert out.run_command == "PORT=8308 npm start" and out.framework == "node"
    assert out.services[0]["install_command"] == "npm install"


def test_command_unchanged_without_node_sass(tmp_path, monkeypatch):
    (tmp_path / "package.json").write_text(json.dumps({"devDependencies": {"sass": "^1.60.0"}}), encoding="utf-8")
    _patch(monkeypatch, date="2026-09-21")
    out = StackDetector()._apply_node_era(_info(), tmp_path)
    assert out.run_command == "PORT=8308 npm start" and out.framework == "node"


def test_existing_era_rule_wins_over_node_sass_rule(tmp_path, monkeypatch):
    _pkg(tmp_path, "^4.12.0", extra={"engines": {"node": "10"}})
    _patch(monkeypatch, date="2026-09-21")
    out = StackDetector()._apply_node_era(_info(), tmp_path)
    assert " node:10 sh -c " in out.run_command  # Fix #104 yolu: engines.node 10, #209 devreye girmez


def test_no_docker_call_when_no_node_sass(tmp_path, monkeypatch):
    (tmp_path / "package.json").write_text(json.dumps({"name": "y"}), encoding="utf-8")
    from backend.services.env_manager import EnvManager
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 24)
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda d: None))

    def forbidden(tag):
        raise AssertionError("docker cagrilmamali")
    monkeypatch.setattr(node_pm, "docker_node_tag_exists", forbidden)
    assert StackDetector()._apply_node_era(_info(), tmp_path).run_command == "PORT=8308 npm start"
