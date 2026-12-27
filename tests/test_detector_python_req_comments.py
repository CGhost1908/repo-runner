"""Tests for Fix #74: stripping comments from requirements.txt and avoiding ghost main.py in pywebview."""
from backend.services.detector import StackDetector
from backend.services.detector_langs import _strip_req_comments


def test_strip_req_comments_removes_full_inline_and_blank_lines():
    raw = (
        "# top-level comment\n"
        "\n"
        "aiohttp>=3.9,<4\n"
        "curl_cffi>=0.7,<1  # inline comment with fastapi\n"
        "   # indented comment with pywebview\n"
        "flask\n"
    )
    assert _strip_req_comments(raw) == "aiohttp>=3.9,<4\ncurl_cffi>=0.7,<1\nflask"


def test_commented_pywebview_with_aiohttp_and_cli_not_pywebview_or_ghost_main(tmp_path):
    (tmp_path / "requirements.txt").write_text(
        "aiohttp>=3.9,<4\n# pywebview is NOT needed: GUI runs in browser\n",
        encoding="utf-8",
    )
    (tmp_path / "moon_cli.py").write_text("import aiohttp\nprint('cli')\n", encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework != "pywebview"
    assert info.run_command is None or "main.py" not in info.run_command


def test_inline_comment_mentioning_fastapi_not_detected_as_fastapi(tmp_path):
    (tmp_path / "requirements.txt").write_text("requests>=2.0 # not fastapi\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("import requests\nprint('ok')\n", encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework != "fastapi"
    assert info.framework == "generic_python"


def test_commented_django_with_real_flask_selects_flask(tmp_path):
    (tmp_path / "requirements.txt").write_text("# django\nflask\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\n", encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=5000)
    assert info.framework == "flask"
    assert info.run_command == "flask --app app.py run --host=0.0.0.0 --port=5000"


def test_real_pywebview_with_app_py_preserves_pywebview_and_command(tmp_path):
    (tmp_path / "requirements.txt").write_text("pywebview>=5.0\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("import webview\nwebview.create_window('App', 'http://localhost')\n", encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "pywebview"
    assert info.entrypoint == "app.py"
    assert info.run_command == "python app.py"


def test_real_pywebview_without_main_py_does_not_emit_ghost_main(tmp_path):
    (tmp_path / "requirements.txt").write_text("pywebview>=5.0\n", encoding="utf-8")
    (tmp_path / "helper.py").write_text("print('helper')\n", encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "pywebview"
    assert info.entrypoint is None
    assert info.run_command is None


def test_real_fastapi_with_main_py_still_detected(tmp_path):
    (tmp_path / "requirements.txt").write_text("fastapi\nuvicorn\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "fastapi"
    assert info.entrypoint == "main.py"
    assert info.run_command == "uvicorn main:app --host 0.0.0.0 --port 8000"


def test_comments_only_requirements_does_not_crash(tmp_path):
    (tmp_path / "requirements.txt").write_text("# only comments\n# pywebview\n   # fastapi\n", encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "generic_python"
    assert info.run_command is None
