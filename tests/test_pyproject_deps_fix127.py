"""Fix #127: requirements yoksa pyproject bagimliliklari okunur; web catisi eklentileri kutuphanedir."""
from backend.services.detector import StackDetector, _python_framework_extension


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_streamlit_component_with_demo_app_runs_demo(tmp_path):
    # andfanilo/streamlit-echarts
    _w(tmp_path, "pyproject.toml", '[project]\nname = "streamlit-echarts"\ndependencies = ["streamlit >= 1.53"]\n')
    _w(tmp_path, "streamlit_echarts/__init__.py", "")
    _w(tmp_path, "demo_app.py", "import json\nimport streamlit as st\n")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "streamlit"
    assert info.install_command == "pip install ."
    assert info.run_command.startswith("python -m streamlit run demo_app.py")


def test_flask_extension_without_entry_is_library_not_phantom_app(tmp_path):
    # pallets-eco/flask-security
    _w(tmp_path, "pyproject.toml", '[project]\nname = "Flask-Security"\ndependencies = ["Flask>=3.0"]\n'
                                   'classifiers = ["Framework :: Flask"]\n')
    _w(tmp_path, "flask_security/__init__.py", "")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "library"
    assert info.run_command is None


def test_flask_app_with_requirements_keeps_default_entry(tmp_path):
    _w(tmp_path, "requirements.txt", "flask\n")
    _w(tmp_path, "app.py", "from flask import Flask\napp = Flask(__name__)\n")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "flask" and "app.py" in info.run_command


def test_extension_name_and_classifier(tmp_path):
    _w(tmp_path, "pyproject.toml", '[project]\nname = "django-foo"\n')
    assert _python_framework_extension(tmp_path)
    _w(tmp_path, "pyproject.toml", '[project]\nname = "myshop"\n')
    assert not _python_framework_extension(tmp_path)
    _w(tmp_path, "setup.cfg", "[metadata]\nclassifiers =\n    Topic :: Software Development :: Libraries\n")
    assert _python_framework_extension(tmp_path)
