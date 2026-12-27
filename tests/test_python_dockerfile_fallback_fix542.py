"""Fix #542: giris dosyasi bulunamayan Python uygulamasini depodaki Dockerfile baslatir."""
import pytest

from backend.services import polyglot
from backend.services.detector import StackDetector


@pytest.fixture(autouse=True)
def _docker_on_path(monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda name, *a, **k: name if name == "docker" else None)


def _repo(tmp_path, files):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8301)


def test_quart_app_started_by_dockerfile(tmp_path):  # ikp4success/shopasource
    info = _repo(tmp_path, {
        "requirements.txt": "quart\nhypercorn\n", "webapp/app.py": "from quart import Quart\napp = Quart(__name__)\n",
        "Dockerfile": 'FROM python:3.13-slim\nEXPOSE 10000\nCMD ["sh", "-c", "hypercorn -b 0.0.0.0:${PORT:-5003} webapp.app:app"]\n'})
    assert info.framework == "dockerfile" and info.install_command.startswith("docker build")
    assert "-p 8301:10000 -e PORT=10000" in info.run_command
    assert info.services[0]["working_dir"] == "." and any("Fix #542" in n for n in info.detected_files)


def test_port_from_cmd_without_expose(tmp_path):  # opendatacube/datacube-ows
    info = _repo(tmp_path, {
        "pyproject.toml": '[project]\nname = "ows"\ndependencies = ["flask"]\n',
        "Dockerfile": ('FROM ubuntu AS base\nCMD ["x", "0.0.0.0:1111"]\nFROM base\nCMD [\\\n"gunicorn", \\\n"-b", \\\n'
                       '"0.0.0.0:8000", \\\n"ows.wsgi"]\n')})
    assert "-p 8301:8000" in info.run_command


def test_frontend_wrapper_directory_is_not_the_working_dir(tmp_path):  # slatinsky/DiscordChatExporter-frontend
    info = _repo(tmp_path, {"src/requirements.txt": "pywebview\n",
                            "Dockerfile": "FROM mongo:9\nEXPOSE 21011\nCMD /dcef/run_container.sh\n"})
    assert info.framework == "dockerfile" and [s["working_dir"] for s in info.services] == ["."]


def test_cli_dockerfile_is_not_a_server(tmp_path):  # aileron-tech/wingbox
    info = _repo(tmp_path, {"requirements.txt": "pyyaml\n",
                            "Dockerfile": 'FROM python:3.12\nENTRYPOINT ["wingbox"]\nCMD ["build", "."]\n'})
    assert info.run_command is None
