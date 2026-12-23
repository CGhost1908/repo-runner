"""Fix #243: yalniz echo ya da CSS/derleyici watch'u calistiran start/dev betigi sunucu sayilmaz (css-reference, una-ui)."""
import json
from pathlib import Path

import pytest

from backend.services.detector import StackDetector
from backend.services.detector_node import _is_non_server_script


def _write(root: Path, data: dict) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "package.json").write_text(json.dumps(data), encoding="utf-8")
    return root


SCRIPTS = {"develop": "node-sass css/website.sass css/website.css", "start": "npm run develop -- --watch"}


@pytest.mark.parametrize("script", [
    "echo 'No start script defined'", "echo hi && exit 0", "true", "npm run develop -- --watch", "pnpm develop",
    "node-sass a.sass b.css --watch", "sass --watch src:dist", "postcss src/in.css -o dist/out.css -w",
    "tailwindcss -i in.css -o out.css --watch",
])
def test_non_server_scripts(script):
    assert _is_non_server_script(script, SCRIPTS) is True


@pytest.mark.parametrize("script", [
    "node server.js", "vite", "next dev", "sass --watch src:dist & node server.js", "npm run serve",
    "echo starting && node server.js", "nodemon app.js", "npm run missing",
])
def test_server_scripts_not_flagged(script):
    assert _is_non_server_script(script, SCRIPTS) is False


def test_css_compiler_site_is_out_of_scope(tmp_path):
    # jgthms/css-reference, jgthms/html-reference: start = `npm run develop -- --watch` (node-sass), main = sass dosyasi
    root = _write(tmp_path / "css", {"name": "css-reference", "main": "css/website.sass", "scripts": SCRIPTS,
                                    "devDependencies": {"node-sass": "^3"}})
    (root / "index.html").write_text("<html></html>", encoding="utf-8")
    stack = StackDetector().analyze(root, 8301)
    assert stack.framework == "library" and stack.run_command is None and not stack.services


def test_echo_start_does_not_hide_real_dev_server(tmp_path):
    root = _write(tmp_path / "app", {"name": "app", "scripts": {"start": "echo 'No start script defined'", "dev": "vite"},
                                     "devDependencies": {"vite": "^5"}})
    info = StackDetector()._inspect_package_json(root / "package.json", 8301)
    assert "dev" in info["run_command"] and "echo" not in info["run_command"]


def test_real_web_app_unchanged(tmp_path):
    root = _write(tmp_path / "web", {"name": "web", "scripts": {"start": "node server.js"},
                                     "dependencies": {"express": "^4"}})
    info = StackDetector()._inspect_package_json(root / "package.json", 8301)
    assert info["run_command"] == "PORT=8301 npm start"
