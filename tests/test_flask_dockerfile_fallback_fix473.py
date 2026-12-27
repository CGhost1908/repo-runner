"""Fix #473: Flask giris dosyasi yoksa hayalet app.py yerine depodaki Dockerfile (ChurtLabs/FlintTrade, `Could not import 'app'`)."""
import pytest

from backend.services import polyglot
from backend.services.detector import StackDetector

DOCKERFILE = ('FROM python:3.14-slim-trixie AS runtime\nWORKDIR /app\nCOPY packages/ packages/\nEXPOSE 5100\n'
              'ENTRYPOINT ["tini", "--"]\nCMD ["./start.sh"]\n')


def _repo(tmp_path, dockerfile=DOCKERFILE):
    (tmp_path / "requirements.txt").write_text("flask>=3.1\nflask-limiter>=3.5\n", encoding="utf-8")
    src = tmp_path / "packages" / "core" / "src" / "flinttrade_core"
    src.mkdir(parents=True)
    (src / "app.py").write_text("from flask import Flask\n\ndef build(cfg):\n    return Flask(__name__)\n", encoding="utf-8")
    if dockerfile:
        (tmp_path / "Dockerfile").write_text(dockerfile, encoding="utf-8")
    return tmp_path


def test_dockerfile_replaces_the_phantom(tmp_path, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda n: "docker")
    info = StackDetector().analyze(_repo(tmp_path), port=8301)
    assert info.framework == "dockerfile" and info.install_command.startswith("docker build ")
    assert "-p 8301:5100 -e PORT=5100" in info.run_command and any("Fix #473" in m for m in info.detected_files)


@pytest.mark.parametrize("dockerfile,docker", [
    (DOCKERFILE, None), ("", "docker"), ('FROM python:3.14\nCMD ["pytest"]\n', "docker")])
def test_without_a_usable_dockerfile_nothing_changes(tmp_path, monkeypatch, dockerfile, docker):
    monkeypatch.setattr(polyglot.shutil, "which", lambda n: docker)
    assert "flask --app app.py" in StackDetector().analyze(_repo(tmp_path, dockerfile), port=8301).run_command


def test_an_existing_entry_still_runs_natively(tmp_path, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda n: "docker")
    (tmp_path / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\n", encoding="utf-8")
    assert StackDetector().analyze(_repo(tmp_path), port=8301).framework == "flask"
