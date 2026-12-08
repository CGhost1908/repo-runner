"""Fix #111: Entry-point'siz generic_python (run_command=None) go.mod + main.go'yu golgelememeli."""
import json
from pathlib import Path

from backend.services.detector import StackDetector

GO_MOD = "module example.com/svc\n\ngo 1.22\n"
GO_MAIN = (
    'package main\n\nimport "net/http"\n\n'
    'func main() { http.ListenAndServe(":8080", nil) }\n'
)
PYPROJECT_BARE = '[project]\nname = "helper"\nversion = "0.1.0"\n'


def _write_tree(root: Path, files: dict[str, str | dict]) -> None:
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(content) if isinstance(content, dict) else content
        target.write_text(text, encoding="utf-8")


def test_entryless_pyproject_with_go_mod_and_main_go_picks_go(tmp_path: Path):
    _write_tree(tmp_path, {
        "pyproject.toml": PYPROJECT_BARE,
        "go.mod": GO_MOD,
        "main.go": GO_MAIN,
    })
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework in ("go", "go_docker")
    assert info.run_command
    assert info.services and info.services[0]["framework"] in ("go", "go_docker")


def test_kiji_proxy_layout_picks_go_over_entryless_pyproject(tmp_path: Path):
    _write_tree(tmp_path, {
        "pyproject.toml": PYPROJECT_BARE,
        "go.mod": GO_MOD,
        "package.json": {"name": "kiji-proxy", "scripts": {"dev": "electron ."}},
        "src/backend/main.go": GO_MAIN,
    })
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework in ("go", "go_docker")
    assert info.run_command
    assert any("go.mod" in note for note in info.detected_files)


def test_flask_app_with_go_mod_preserves_flask(tmp_path: Path):
    _write_tree(tmp_path, {
        "requirements.txt": "flask\n",
        "app.py": "from flask import Flask\napp = Flask(__name__)\n",
        "go.mod": GO_MOD,
        "main.go": GO_MAIN,
    })
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "flask"
    assert info.run_command is not None


def test_generic_python_with_run_command_preserves_python_over_go_mod(tmp_path: Path):
    _write_tree(tmp_path, {
        "pyproject.toml": PYPROJECT_BARE,
        "main.py": "print('running server')\n",
        "go.mod": GO_MOD,
        "main.go": GO_MAIN,
    })
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "generic_python"
    assert info.run_command == "python main.py"


def test_entryless_pyproject_alone_does_not_switch_to_go(tmp_path: Path):
    _write_tree(tmp_path, {
        "pyproject.toml": PYPROJECT_BARE,
    })
    info = StackDetector().analyze(tmp_path, 8000)
    assert not info.framework.startswith("go")
    assert info.framework in ("generic_python", "library")
    assert info.run_command is None


def test_go_mod_without_main_go_and_entryless_pyproject_does_not_crash(tmp_path: Path):
    _write_tree(tmp_path, {
        "pyproject.toml": PYPROJECT_BARE,
        "go.mod": GO_MOD,
    })
    info = StackDetector().analyze(tmp_path, 8000)
    assert not info.framework.startswith("go")
    assert info.framework in ("generic_python", "library")
    assert info.run_command is None
