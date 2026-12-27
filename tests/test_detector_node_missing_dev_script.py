"""Fix #77: scripts.dev olmayan Vite/Next/Astro projelerinde hayalet npm run dev uretilmemesi."""
import json
from pathlib import Path

from backend.services.detector import StackDetector


def _write_pkg(root: Path, data: dict) -> Path:
    pkg = root / "package.json"
    pkg.write_text(json.dumps(data), encoding="utf-8")
    return pkg


def test_vite_with_concurrently_start_uses_npm_start_without_flags(tmp_path: Path):
    pkg = _write_pkg(
        tmp_path,
        {
            "name": "git-proxy-like",
            "devDependencies": {"vite": "^8.0.0"},
            "scripts": {
                "client": "vite",
                "server": "tsx index.ts",
                "start": 'concurrently "npm run server" "npm run client"',
            },
        },
    )
    info = StackDetector()._inspect_package_json(pkg, 8000)
    assert info["run_command"] == "npm start"
    assert "npm run dev" not in info["run_command"]
    assert info["port"] == 8000


def test_vite_with_only_serve_script_uses_npm_run_serve_with_port(tmp_path: Path):
    pkg = _write_pkg(
        tmp_path,
        {
            "name": "vite-serve",
            "devDependencies": {"vite": "^5.0.0"},
            "scripts": {"serve": "vite"},
        },
    )
    info = StackDetector()._inspect_package_json(pkg, 8000)
    assert info["run_command"] == "npm run serve -- --host 0.0.0.0 --port 8000"
    assert info["port"] == 8000


def test_vite_with_only_custom_client_script_uses_npm_run_client(tmp_path: Path):
    pkg = _write_pkg(
        tmp_path,
        {
            "name": "vite-client",
            "devDependencies": {"vite": "^5.0.0"},
            "scripts": {
                "build": "vite build",
                "client": "vite --config vite.config.ts",
            },
        },
    )
    info = StackDetector()._inspect_package_json(pkg, 8000)
    assert info["run_command"] == "npm run client -- --host 0.0.0.0 --port 8000"
    assert "npm run dev" not in info["run_command"]
    assert "npm run build" not in info["run_command"]


def test_next_with_start_script_and_no_dev_uses_npm_start(tmp_path: Path):
    pkg = _write_pkg(
        tmp_path,
        {
            "name": "next-start",
            "dependencies": {"next": "^14.0.0"},
            "scripts": {"start": "next start"},
        },
    )
    info = StackDetector()._inspect_package_json(pkg, 8000)
    assert "npm run dev" not in info["run_command"]
    assert info["run_command"].startswith("npm start")
    assert info["run_command"] == "npm start -- -p 8000"


def test_astro_with_start_script_and_no_dev_uses_npm_start(tmp_path: Path):
    pkg = _write_pkg(
        tmp_path,
        {
            "name": "astro-start",
            "dependencies": {"astro": "^4.0.0"},
            "scripts": {"start": "astro dev"},
        },
    )
    info = StackDetector()._inspect_package_json(pkg, 8000)
    assert "npm run dev" not in info["run_command"]
    assert info["run_command"].startswith("npm start")
    assert info["run_command"] == "npm start -- --host 0.0.0.0 --port 8000"


def test_classic_vite_with_dev_script_preserved(tmp_path: Path):
    pkg = _write_pkg(
        tmp_path,
        {
            "name": "classic-vite",
            "devDependencies": {"vite": "^5.0.0"},
            "scripts": {"dev": "vite"},
        },
    )
    info = StackDetector()._inspect_package_json(pkg, 8000)
    assert info["run_command"] == "npm run dev -- --host 0.0.0.0 --port 8000"
    assert info["port"] == 8000


def test_vite_with_start_fixed_port_preserves_port_without_double_flag(tmp_path: Path):
    pkg = _write_pkg(
        tmp_path,
        {
            "name": "vite-fixed-start",
            "devDependencies": {"vite": "^5.0.0"},
            "scripts": {"start": "vite --port 4173"},
        },
    )
    info = StackDetector()._inspect_package_json(pkg, 8000)
    assert info["port"] == 4173
    assert info["run_command"] == "npm start -- --host 0.0.0.0"
    assert "--port" not in info["run_command"]


def test_vite_with_empty_scripts_has_no_phantom_command(tmp_path: Path):
    pkg = _write_pkg(
        tmp_path,
        {
            "name": "vite-empty-scripts",
            "devDependencies": {"vite": "^5.0.0"},
            "scripts": {},
        },
    )
    info = StackDetector()._inspect_package_json(pkg, 8000)
    # Fix #158: scripts bos ve index.html yok -> 'npm run dev' uydurulmaz
    assert info["run_command"] is None
