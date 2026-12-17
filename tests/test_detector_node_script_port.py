import json

import pytest

from backend.services.detector import StackDetector
from backend.services.detector_node import _extract_script_port


def _write_pkg(root, data: dict):
    pkg = root / "package.json"
    pkg.write_text(json.dumps(data), encoding="utf-8")
    return pkg


def test_extract_script_port_env_port_node_server(tmp_path):
    pkg = _write_pkg(
        tmp_path,
        {"name": "api", "dependencies": {"express": "^4.18.0"}, "scripts": {"start": "PORT=9000 node server.js"}},
    )
    info = StackDetector()._inspect_package_json(pkg, 3000)
    assert info["port"] == 9000
    assert info["run_command"] == "npm start"
    assert "PORT=3000" not in info["run_command"]


def test_extract_script_port_vite_space_port_no_double_flag(tmp_path):
    pkg = _write_pkg(
        tmp_path,
        {"name": "web", "devDependencies": {"vite": "^5.0.0"}, "scripts": {"dev": "vite --port 4000"}},
    )
    info = StackDetector()._inspect_package_json(pkg, 5173)
    assert info["port"] == 4000
    assert info["run_command"] == "npm run dev -- --host 0.0.0.0"
    assert "--port" not in info["run_command"]


def test_extract_script_port_vite_equals_port(tmp_path):
    pkg = _write_pkg(
        tmp_path,
        {"name": "web", "devDependencies": {"vite": "^5.0.0"}, "scripts": {"dev": "vite --port=4173"}},
    )
    info = StackDetector()._inspect_package_json(pkg, 5173)
    assert info["port"] == 4173
    assert info["run_command"] == "npm run dev -- --host 0.0.0.0"
    assert "--port" not in info["run_command"]


def test_extract_script_port_next_short_p_no_double_flag(tmp_path):
    pkg = _write_pkg(
        tmp_path,
        {"name": "web", "dependencies": {"next": "^14.0.0"}, "scripts": {"dev": "next dev -p 3001"}},
    )
    info = StackDetector()._inspect_package_json(pkg, 3000)
    assert info["port"] == 3001
    assert info["run_command"] == "npm run dev"
    assert " -p " not in info["run_command"]


@pytest.mark.parametrize("script", ["PORT=$PORT node index.js", "PORT=${PORT} node index.js"])
def test_extract_script_port_ignores_shell_variables(tmp_path, script):
    pkg = _write_pkg(
        tmp_path,
        {"name": "api", "dependencies": {"express": "^4.18.0"}, "scripts": {"start": script}},
    )
    info = StackDetector()._inspect_package_json(pkg, 8000)
    assert info["port"] == 8000
    assert info["run_command"] == "PORT=8000 npm start"


@pytest.mark.parametrize("script", ["vite --port 80", "vite --port 99999", "vite --port 1023", "vite --port 65536"])
def test_extract_script_port_ignores_out_of_range(tmp_path, script):
    pkg = _write_pkg(
        tmp_path,
        {"name": "web", "devDependencies": {"vite": "^5.0.0"}, "scripts": {"dev": script}},
    )
    info = StackDetector()._inspect_package_json(pkg, 5173)
    assert info["port"] == 5173
    assert info["run_command"] == "npm run dev -- --host 0.0.0.0 --port 5173"


def test_normal_vite_and_express_without_fixed_port_unchanged(tmp_path):
    vite_dir = tmp_path / "vite_app"
    vite_dir.mkdir()
    vite_pkg = _write_pkg(
        vite_dir,
        {"name": "web", "devDependencies": {"vite": "^5.0.0"}, "scripts": {"dev": "vite"}},
    )
    vite_info = StackDetector()._inspect_package_json(vite_pkg, 5173)
    assert vite_info["port"] == 5173
    assert vite_info["run_command"] == "npm run dev -- --host 0.0.0.0 --port 5173"

    exp_dir = tmp_path / "exp_app"
    exp_dir.mkdir()
    exp_pkg = _write_pkg(
        exp_dir,
        {"name": "api", "dependencies": {"express": "^4.18.0"}, "scripts": {"start": "node server.js"}},
    )
    exp_info = StackDetector()._inspect_package_json(exp_pkg, 3000)
    assert exp_info["port"] == 3000
    assert exp_info["run_command"] == "PORT=3000 npm start"


@pytest.mark.parametrize("pkg_data", [{"name": "empty", "scripts": {}}, {"name": "no-scripts"}])
def test_empty_or_missing_scripts_safe(tmp_path, pkg_data):
    pkg = _write_pkg(tmp_path, pkg_data)
    info = StackDetector()._inspect_package_json(pkg, 3000)
    assert info["port"] == 3000
    # Fix #158: start betigi ve server.js yok -> 'npm start' uydurulmaz
    assert info["run_command"] is None


def test_extract_script_port_helper_boundaries_and_non_port_vars():
    assert _extract_script_port("") is None
    assert _extract_script_port("MY_PORT=9000 node server.js") is None
    assert _extract_script_port("vite --port 1024") == 1024
    assert _extract_script_port("vite --port 65535") == 65535
    assert _extract_script_port("next dev -p=3002") == 3002
