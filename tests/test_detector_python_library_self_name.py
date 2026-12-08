"""Fix #107: pyproject.toml paket adi/metadata yerine yalniz gercek bagimliliklari tara."""
from pathlib import Path

from backend.services.detector import StackDetector


def _write(base: Path, rel: str, content: str) -> Path:
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def test_flask_self_name_with_console_script_is_library(tmp_path: Path):
    """Acik is 34 kaniti: pallets/flask kendi adindan dolayi generic_python kalmamali, library olmali."""
    _write(
        tmp_path,
        "pyproject.toml",
        (
            '[project]\n'
            'name = "Flask"\n'
            'description = "A simple framework for building complex web applications."\n'
            'dependencies = ["werkzeug>=3.0", "jinja2>=3.1"]\n\n'
            '[project.scripts]\n'
            'flask = "flask.cli:main"\n'
        ),
    )
    _write(tmp_path, "src/flask/__init__.py", "")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework == "library"
    assert info.run_command is None
    assert info.install_command is None


def test_fastapi_self_name_urls_and_description_is_library(tmp_path: Path):
    _write(
        tmp_path,
        "pyproject.toml",
        (
            '[project]\n'
            'name = "fastapi"\n'
            'description = "FastAPI framework, high performance"\n'
            'dependencies = ["pydantic>=2.0"]\n\n'
            '[project.urls]\n'
            'Homepage = "https://github.com/fastapi/fastapi"\n'
        ),
    )
    _write(tmp_path, "fastapi/__init__.py", "")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework == "library"
    assert info.run_command is None


def test_app_depending_on_flask_without_entrypoint_stays_generic_python(tmp_path: Path):
    _write(
        tmp_path,
        "pyproject.toml",
        (
            '[project]\n'
            'name = "my-web-app"\n'
            'dependencies = ["flask>=3.0"]\n'
        ),
    )
    _write(tmp_path, "my_web_app/__init__.py", "")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework == "generic_python"
    assert info.framework != "library"


def test_poetry_django_helper_with_only_python_dep_is_library(tmp_path: Path):
    _write(
        tmp_path,
        "pyproject.toml",
        (
            '[tool.poetry]\n'
            'name = "django-helper"\n'
            'description = "Helper utilities for django projects"\n\n'
            '[tool.poetry.dependencies]\n'
            'python = "^3.11"\n'
        ),
    )
    _write(tmp_path, "django_helper/__init__.py", "")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework == "library"
    assert info.run_command is None


def test_poetry_app_depending_on_fastapi_stays_generic_python(tmp_path: Path):
    _write(
        tmp_path,
        "pyproject.toml",
        (
            '[tool.poetry]\n'
            'name = "my-poetry-api"\n\n'
            '[tool.poetry.dependencies]\n'
            'python = "^3.11"\n'
            'fastapi = "^0.110"\n'
        ),
    )
    _write(tmp_path, "my_poetry_api/__init__.py", "")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework == "generic_python"
    assert info.framework != "library"


def test_malformed_pyproject_does_not_crash(tmp_path: Path):
    _write(tmp_path, "pyproject.toml", "[project\nname = 'broken\n")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework in ("generic_python", "library")


def test_pyproject_without_deps_plus_requirements_flask_not_library(tmp_path: Path):
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "sample-pkg"\nversion = "0.1.0"\n',
    )
    _write(tmp_path, "requirements.txt", "flask>=3.0\n")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework == "flask"
    assert info.framework != "library"


def test_pyproject_deps_text_extracts_only_runtime_deps_and_falls_back_on_bad_toml(tmp_path: Path):
    pep621 = _write(
        tmp_path,
        "pep621/pyproject.toml",
        (
            '[project]\n'
            'name = "Flask"\n'
            'description = "FastAPI or Django inspired"\n'
            'classifiers = ["Framework :: Flask"]\n'
            'dependencies = ["Werkzeug>=3.0", "Jinja2>=3.1"]\n\n'
            '[project.urls]\n'
            'Docs = "https://flask.palletsprojects.com"\n\n'
            '[tool.pytest.ini_options]\n'
            'markers = ["uvicorn"]\n'
        ),
    )
    text = StackDetector._pyproject_deps_text(pep621)
    assert "werkzeug>=3.0" in text
    assert "jinja2>=3.1" in text
    assert "flask" not in text
    assert "fastapi" not in text
    assert "django" not in text
    assert "uvicorn" not in text

    poetry_flit = _write(
        tmp_path,
        "poetry_flit/pyproject.toml",
        (
            '[tool.poetry]\n'
            'name = "flask-plugin"\n\n'
            '[tool.poetry.dependencies]\n'
            'python = "^3.11"\n'
            'Click = "^8.1"\n\n'
            '[tool.flit.metadata]\n'
            'module = "gradio_helper"\n'
            'requires = ["Requests>=2.31"]\n'
        ),
    )
    pf_text = StackDetector._pyproject_deps_text(poetry_flit)
    assert "click" in pf_text
    assert "requests>=2.31" in pf_text
    assert "python" not in pf_text
    assert "flask" not in pf_text
    assert "gradio" not in pf_text

    bad = _write(tmp_path, "bad/pyproject.toml", 'name = "Flask"\n[broken')
    assert "flask" in StackDetector._pyproject_deps_text(bad)
