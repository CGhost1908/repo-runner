"""Fix #75: Python CLI/paket reposunda hayalet fastapi/flask komutu uretilmemesi."""
from backend.services.detector import StackDetector
from backend.services.detector_langs import _FIX75_NOTE, _has_python_cli_scripts


def _write(base, rel: str, content: str) -> None:
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def test_vllm_like_pyproject_scripts_and_fastapi_req_no_entrypoint(tmp_path):
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mycli"\nversion = "0.1.0"\n\n[project.scripts]\nmycli = "pkg.cli:main"\n',
    )
    _write(tmp_path, "requirements/common.txt", "fastapi>=0.115\n")
    _write(tmp_path, "pkg/cli.py", "def main():\n    pass\n")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework != "fastapi"
    assert info.framework == "cli"
    assert info.run_command is None
    assert _FIX75_NOTE in (info.detected_files or [])


def test_pyproject_scripts_and_flask_req_no_entrypoint(tmp_path):
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "mycli"\nversion = "0.1.0"\n\n[project.scripts]\nmycli = "pkg.cli:main"\n',
    )
    _write(tmp_path, "requirements/common.txt", "flask>=3.0\n")
    _write(tmp_path, "pkg/cli.py", "def main():\n    pass\n")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework != "flask"
    assert info.framework == "cli"
    assert info.run_command is None
    assert _FIX75_NOTE in (info.detected_files or [])


def test_setup_py_console_scripts_and_fastapi_no_entrypoint(tmp_path):
    _write(
        tmp_path,
        "setup.py",
        'from setuptools import setup\nsetup(name="tool", entry_points={"console_scripts": ["tool=pkg:main"]})\n',
    )
    _write(tmp_path, "requirements.txt", "fastapi>=0.110\n")
    _write(tmp_path, "pkg/__init__.py", "")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework != "fastapi"
    assert info.framework == "cli"
    assert info.run_command is None
    assert _FIX75_NOTE in (info.detected_files or [])


def test_poetry_scripts_and_fastapi_no_entrypoint(tmp_path):
    _write(
        tmp_path,
        "pyproject.toml",
        '[tool.poetry]\nname = "pcli"\n\n[tool.poetry.scripts]\npcli = "pcli.main:app"\n',
    )
    _write(tmp_path, "requirements.txt", "fastapi>=0.115\n")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework == "cli"
    assert info.run_command is None


def test_pyproject_scripts_with_real_app_main_keeps_fastapi(tmp_path):
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "svc"\n\n[project.scripts]\nsvc-cli = "svc.cli:main"\n',
    )
    _write(tmp_path, "requirements.txt", "fastapi>=0.115\nuvicorn\n")
    _write(tmp_path, "app/main.py", "from fastapi import FastAPI\napp = FastAPI()\n")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework == "fastapi"
    assert info.entrypoint == "app/main.py"
    assert "uvicorn app.main:app" in (info.run_command or "")


def test_no_scripts_with_real_main_py_keeps_fastapi(tmp_path):
    _write(tmp_path, "requirements.txt", "fastapi>=0.115\n")
    _write(tmp_path, "main.py", "from fastapi import FastAPI\napp = FastAPI()\n")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework == "fastapi"
    assert info.entrypoint == "main.py"
    assert "uvicorn main:app" in (info.run_command or "")


def test_no_scripts_with_real_app_py_keeps_flask(tmp_path):
    _write(tmp_path, "requirements.txt", "flask>=3.0\n")
    _write(tmp_path, "app.py", "from flask import Flask\napp = Flask(__name__)\n")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework == "flask"
    assert info.entrypoint == "app.py"
    assert "flask --app app.py" in (info.run_command or "")


def test_broken_pyproject_toml_does_not_crash(tmp_path):
    (tmp_path / "pyproject.toml").write_bytes(b"\xff\xfe[broken toml\n===invalid\n")
    _write(tmp_path, "requirements.txt", "fastapi>=0.115\n")

    assert _has_python_cli_scripts(tmp_path) is False
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "fastapi"
