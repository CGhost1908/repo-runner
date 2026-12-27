import json
import os

import pytest

from backend.services.detector import StackDetector
from backend.services.node_pm import posix_script_env


def _write_pkg(root, data: dict):
    pkg = root / "package.json"
    pkg.write_text(json.dumps(data), encoding="utf-8")
    return pkg


@pytest.mark.parametrize(
    ("lockfile", "expected_pm"),
    [
        ("pnpm-lock.yaml", "pnpm"),
        ("yarn.lock", "yarn"),
        (None, "npm"),
    ],
)
def test_package_manager_from_lockfile(tmp_path, lockfile, expected_pm):
    pkg = _write_pkg(
        tmp_path,
        {"name": "web", "scripts": {"dev": "vite"}, "devDependencies": {"vite": "^5.0.0"}},
    )
    if lockfile:
        (tmp_path / lockfile).write_text("", encoding="utf-8")

    info = StackDetector()._inspect_package_json(pkg, 5173)

    assert info["install_command"] == f"{expected_pm} install"
    assert info["run_command"].startswith(f"{expected_pm} run dev ")


def test_script_priority_among_dev_start_serve(tmp_path):
    detector = StackDetector()

    # Vue prefers dev over serve/start, and falls back to serve when dev is absent.
    vue_both = tmp_path / "vue_both"
    vue_both.mkdir()
    pkg_vue_both = _write_pkg(
        vue_both,
        {"name": "v1", "dependencies": {"vue": "^3.0.0"}, "scripts": {"dev": "vue-cli-service dev", "serve": "vue-cli-service serve", "start": "node s.js"}},
    )
    assert detector._inspect_package_json(pkg_vue_both, 5173)["run_command"] == "npm run dev -- --port 5173"

    vue_serve = tmp_path / "vue_serve"
    vue_serve.mkdir()
    pkg_vue_serve = _write_pkg(
        vue_serve,
        {"name": "v2", "dependencies": {"vue": "^3.0.0"}, "scripts": {"serve": "vue-cli-service serve", "start": "node s.js"}},
    )
    assert detector._inspect_package_json(pkg_vue_serve, 5173)["run_command"] == "npm run serve -- --port 5173"

    # Express and fallback Node prefer start over dev; dev is used only when start is absent.
    exp_dir = tmp_path / "express_both"
    exp_dir.mkdir()
    pkg_exp = _write_pkg(
        exp_dir,
        {"name": "api", "dependencies": {"express": "^4.18.0"}, "scripts": {"dev": "nodemon", "start": "node index.js"}},
    )
    assert detector._inspect_package_json(pkg_exp, 3000)["run_command"] == "PORT=3000 npm start"

    fb_dev = tmp_path / "fallback_dev"
    fb_dev.mkdir()
    pkg_fb_dev = _write_pkg(fb_dev, {"name": "svc", "scripts": {"dev": "tsx watch index.ts", "serve": "serve dist"}})
    assert detector._inspect_package_json(pkg_fb_dev, 3000)["run_command"] == "npm run dev -- --port 3000"


def test_port_injection_and_script_port_behavior(tmp_path):
    detector = StackDetector()

    # Fix #62: _inspect_package_json_npm honours fixed ports in selected dev/start scripts
    # and avoids injecting conflicting --port or PORT= flags.
    dev_pkg = _write_pkg(
        tmp_path,
        {"name": "app", "scripts": {"dev": "tsx watch index.ts --port 9000"}},
    )
    info_dev = detector._inspect_package_json(dev_pkg, 4000)
    assert info_dev["port"] == 9000
    assert info_dev["run_command"] == "npm run dev"

    start_dir = tmp_path / "api"
    start_dir.mkdir()
    start_pkg = _write_pkg(
        start_dir,
        {"name": "api", "dependencies": {"express": "^4.18.0"}, "scripts": {"start": "PORT=9000 node server.js"}},
    )
    info_start = detector._inspect_package_json(start_pkg, 4000)
    assert info_start["port"] == 9000
    assert info_start["run_command"] == "npm start"


@pytest.mark.parametrize("field", ["main", "exports"])
def test_node_library_without_runnable_scripts(tmp_path, field):
    _write_pkg(
        tmp_path,
        {"name": "my-lib", "version": "1.0.0", field: "./dist/index.js", "scripts": {"build": "tsc", "test": "vitest"}},
    )

    info = StackDetector().analyze(tmp_path)

    assert info.is_standard is True
    assert info.framework == "library"
    assert info.install_command is None
    assert info.run_command is None
    assert info.services == []


def test_posix_env_script_windows_handling(tmp_path, monkeypatch):
    # _inspect_package_json does not rewrite POSIX env assignments inside scripts.start;
    # Windows execution relies on posix_script_env() enabling npm/pnpm shell emulators.
    pkg = _write_pkg(tmp_path, {"name": "svc", "scripts": {"start": "NODE_ENV=production node x.js"}})
    info = StackDetector()._inspect_package_json(pkg, 8000)
    assert info["run_command"] == "PORT=8000 npm start"

    monkeypatch.setattr(os, "name", "nt")
    env = posix_script_env()
    assert env["npm_config_shell_emulator"] == "true"
    assert env["pnpm_config_shell_emulator"] == "true"


def test_yaml_port_nested_and_malformed_values():
    cfg = (
        "app:\n"
        "  baseUrl: 'http://localhost:3001/app'\n"
        "backend:\n"
        "  listen:\n"
        "    port: 7008\n"
    )
    assert StackDetector._yaml_port(cfg, ("backend", "listen", "port")) == 7008
    assert StackDetector._yaml_port(cfg, ("app", "baseUrl"), leaf="url") == 3001

    bad_non_numeric = "backend:\n  listen:\n    port: not_a_port\n"
    bad_too_long = "backend:\n  listen:\n    port: 999999\n"
    bad_empty = "backend:\n  listen:\n    port:\n"
    assert StackDetector._yaml_port(bad_non_numeric, ("backend", "listen", "port")) is None
    assert StackDetector._yaml_port(bad_too_long, ("backend", "listen", "port")) is None
    assert StackDetector._yaml_port(bad_empty, ("backend", "listen", "port")) is None


def test_detect_frontend_subservice_finds_frontend_package_json(tmp_path):
    detector = StackDetector()
    assert detector._detect_frontend_subservice(tmp_path, 5173) is None

    fe_dir = tmp_path / "frontend"
    fe_dir.mkdir()
    _write_pkg(
        fe_dir,
        {"name": "fe", "scripts": {"dev": "vite"}, "devDependencies": {"vite": "^5.0.0"}},
    )

    sub = detector._detect_frontend_subservice(tmp_path, 5173)
    assert sub is not None
    assert sub["id"] == "frontend"
    assert sub["role"] == "frontend"
    assert sub["working_dir"] == "frontend"
    assert sub["framework"] == "vite"
    assert sub["port"] == 5173
    assert sub["run_command"] == "npm run dev -- --host 0.0.0.0 --port 5173"
