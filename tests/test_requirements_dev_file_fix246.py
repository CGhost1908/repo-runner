"""Fix #246: amaca ozgu requirements dosyasi (requirements-dev.txt ...) uygulamanin bagimlilik listesi sayilmaz.

(marcelo-earth/generative-manim, 4 kayit: bulanik eslesme `requirements-dev.txt` (yalniz pytest) dosyasini sectigi icin
streamlit hic kurulmuyordu; asil bagimliliklar pyproject.toml'daydi.) Ag ve surec yok; yalniz dosya sistemi.
"""
import pytest

from backend.services.detector import StackDetector
from backend.services.stack_info import find_requirements

POETRY = '[tool.poetry]\nname = "x"\nversion = "0"\n[tool.poetry.dependencies]\nstreamlit = "^1.14.0"\n'


def _w(root, rel, text=""):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("name", ["requirements-dev.txt", "requirements_test.txt", "requirements-docs.txt",
                                  "requirements-dev-ci.txt"])
def test_purpose_file_is_ignored_when_project_file_declares_dependencies(tmp_path, name):
    _w(tmp_path, name, "pytest\n")
    _w(tmp_path, "pyproject.toml", POETRY)
    assert find_requirements(tmp_path) is None


@pytest.mark.parametrize("project_file", ["setup.py", "Pipfile", "setup.cfg"])
def test_other_project_files_also_count(tmp_path, project_file):
    _w(tmp_path, "requirements-dev.txt", "pytest\n")
    _w(tmp_path, project_file, "x\n")
    assert find_requirements(tmp_path) is None


def test_purpose_file_without_any_other_declaration_keeps_old_behavior(tmp_path):
    _w(tmp_path, "requirements-dev.txt", "flask\n")
    assert find_requirements(tmp_path) == "requirements-dev.txt"


def test_exact_name_and_typo_are_unchanged(tmp_path):
    _w(tmp_path, "pyproject.toml", POETRY)
    _w(tmp_path, "reqiurements.txt", "flask\n")
    assert find_requirements(tmp_path) == "reqiurements.txt"
    _w(tmp_path, "requirements.txt", "flask\n")
    _w(tmp_path, "requirements-dev.txt", "pytest\n")
    assert find_requirements(tmp_path) == "requirements.txt"


def test_requirements_subdirectory_fallback_is_unchanged(tmp_path):
    _w(tmp_path, "requirements-dev.txt", "pytest\n")
    _w(tmp_path, "pyproject.toml", POETRY)
    _w(tmp_path, "requirements/base.txt", "flask\n")
    assert find_requirements(tmp_path) == "requirements/base.txt"


def test_streamlit_app_with_dev_only_requirements_installs_from_pyproject(tmp_path):
    _w(tmp_path, "requirements-dev.txt", "pytest>=8\npytest-mock\n")
    _w(tmp_path, "pyproject.toml", POETRY)
    _w(tmp_path, "main.py", "import streamlit as st\nst.title('x')\n")
    info = StackDetector().analyze(tmp_path, port=8301)
    assert info.framework == "streamlit"
    assert "requirements-dev.txt" not in (info.install_command or "")
    assert info.install_command == "pip install ."


def test_streamlit_app_with_real_requirements_is_unchanged(tmp_path):
    _w(tmp_path, "requirements.txt", "streamlit\n")
    _w(tmp_path, "requirements-dev.txt", "pytest\n")
    _w(tmp_path, "main.py", "import streamlit as st\n")
    info = StackDetector().analyze(tmp_path, port=8301)
    assert info.install_command == "pip install -r requirements.txt"
