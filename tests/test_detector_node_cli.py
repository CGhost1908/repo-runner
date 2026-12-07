import json
from pathlib import Path

import pytest

from backend.services.detector import StackDetector


def _write_pkg(repo: Path, payload: dict) -> None:
    (repo / "package.json").write_text(json.dumps(payload), encoding="utf-8")


def test_string_bin_with_commander_is_cli(tmp_path: Path):
    _write_pkg(tmp_path, {
        "name": "my-cli",
        "version": "1.0.0",
        "bin": "./bin/cli.js",
        "dependencies": {"commander": "^11.0.0"},
        "scripts": {"test": "node test.js"},
    })
    info = StackDetector().analyze(tmp_path)
    assert info.framework == "cli"
    assert info.is_standard is True
    assert info.install_command is None
    assert info.run_command is None
    assert info.services == []
    assert any("node_cli" in f and "./bin/cli.js" in f for f in info.detected_files)


def test_dict_bin_with_yargs_is_cli(tmp_path: Path):
    _write_pkg(tmp_path, {
        "name": "multi-cli",
        "main": "src/index.js",
        "exports": {".": "./src/index.js"},
        "bin": {"alpha": "bin/alpha.js", "beta": "bin/beta.js"},
        "dependencies": {"yargs": "^17.0.0"},
        "scripts": {"test": "jest"},
    })
    info = StackDetector().analyze(tmp_path)
    assert info.framework == "cli"
    assert info.is_standard is True
    assert info.install_command is None
    assert info.run_command is None
    assert info.services == []
    assert any("alpha,beta" in f for f in info.detected_files)


def test_bin_with_express_hybrid_remains_web_service(tmp_path: Path):
    _write_pkg(tmp_path, {
        "name": "hybrid-server-cli",
        "bin": {"myserver": "bin/server.js"},
        "dependencies": {"express": "^4.18.0", "commander": "^11.0.0"},
        "scripts": {"start": "node bin/server.js"},
    })
    info = StackDetector().analyze(tmp_path)
    assert info.framework != "cli"
    assert info.run_command is not None
    assert info.services


def test_bin_with_vite_and_dev_script_remains_web_service(tmp_path: Path):
    _write_pkg(tmp_path, {
        "name": "vite-tool",
        "bin": "bin/tool.js",
        "devDependencies": {"vite": "^5.0.0"},
        "scripts": {"dev": "vite", "build": "vite build"},
    })
    info = StackDetector().analyze(tmp_path)
    assert info.framework != "cli"
    assert info.run_command is not None
    assert info.services


@pytest.mark.parametrize("bin_value", ["", "   ", {}, {"cmd": ""}, {"": "bin/cmd.js"}])
def test_empty_bin_does_not_classify_as_cli(tmp_path: Path, bin_value):
    _write_pkg(tmp_path, {
        "name": "not-a-cli",
        "bin": bin_value,
        "scripts": {"start": "node index.js"},
    })
    (tmp_path / "index.js").write_text("console.log('hi');", encoding="utf-8")
    info = StackDetector().analyze(tmp_path)
    assert info.framework != "cli"


def test_no_bin_with_main_and_exports_remains_library(tmp_path: Path):
    _write_pkg(tmp_path, {
        "name": "pure-lib",
        "main": "dist/index.js",
        "exports": {".": "./dist/index.js"},
        "scripts": {"build": "tsc"},
    })
    info = StackDetector().analyze(tmp_path)
    assert info.framework == "library"
    assert info.install_command is None
    assert info.run_command is None


def test_bin_with_dockerfile_preserves_dockerfile_path(tmp_path: Path):
    _write_pkg(tmp_path, {
        "name": "docker-cli",
        "bin": "./bin/cli.js",
        "dependencies": {"commander": "^11.0.0"},
    })
    (tmp_path / "Dockerfile").write_text("FROM node:20-alpine\nEXPOSE 8080\nCMD [\"node\", \"bin/cli.js\"]\n", encoding="utf-8")
    info = StackDetector().analyze(tmp_path)
    assert info.framework != "cli"
    assert info.has_dockerfile is True


def test_broken_package_json_does_not_crash(tmp_path: Path):
    (tmp_path / "package.json").write_text("{broken json", encoding="utf-8")
    info = StackDetector().analyze(tmp_path)
    assert info.framework != "cli"


def test_bin_with_frontend_subservice_not_cli(tmp_path: Path):
    _write_pkg(tmp_path, {
        "name": "cli-plus-web",
        "bin": "./bin/cli.js",
        "scripts": {"start": "node server.js"},
    })
    fe = tmp_path / "frontend"
    fe.mkdir()
    _write_pkg(fe, {"name": "web-ui", "dependencies": {"react": "^18.0.0"}, "scripts": {"dev": "vite"}})
    info = StackDetector().analyze(tmp_path)
    assert info.framework != "cli"
