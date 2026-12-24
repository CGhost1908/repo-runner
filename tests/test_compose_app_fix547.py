"""Fix #547: uygulamayi compose servisinin kokte olmayan Dockerfile'i baslatir."""
import pytest

from backend.services import command_risk, compose_app
from backend.services.detector import StackDetector

COMPOSE = '''x-app: &app
  build:
    context: ./
    dockerfile: ./docker/local/app/Dockerfile
  env_file:
    - docker/local/app/config.env
    - docker/local/app/config.secrets.env
  volumes:
    - ./data/static:/home/app/data/static
    - .:/home/app/src
services:
  db:
    image: postgres:17.6
  app:
    <<: *app
    command: sh /home/app/docker/start-app
    ports:
      - "${APP_HOST_PORT:-8000}:8000"
  worker:
    <<: *app
    ports: []
  sandbox:
    build:
      context: ../sandbox
    profiles: [sandbox]
    ports: ["127.0.0.1:8888:8000"]
    volumes: ["/var/run/docker.sock:/var/run/docker.sock"]
'''


@pytest.fixture(autouse=True)
def _docker_on_path(monkeypatch):
    monkeypatch.setattr(compose_app.shutil, "which", lambda name: name)


def _repo(tmp_path, compose=COMPOSE):
    files = {"docker-compose.yml": compose, "docker/local/app/Dockerfile": "FROM debian\n",
             "docker/local/app/config.env": "DB_HOST=db\nDB_PASSWORD=dbpass\nQUOTED='a b'\n",
             "docker/local/app/config.secrets.env.example": "OPENAI_API_KEY=\n",
             "pyproject.toml": '[project]\nname = "daiv"\nversion = "1"\ndependencies = ["django"]\n'}
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8301)


def test_app_service_with_nested_dockerfile(tmp_path):  # srtab/daiv
    info = _repo(tmp_path)
    assert info.framework == "dockerfile"
    assert " -f docker/local/app/Dockerfile ." in info.install_command
    run = info.run_command
    assert "-p 8301:8000" in run and "-e DB_HOST=db" in run and "-e DB_PASSWORD=dbpass" in run
    assert "--env-file docker/local/app/config.env --env-file docker/local/app/config.secrets.env.example" in run
    assert run.endswith("sh /home/app/docker/start-app") and ":/home/app/src\"" in run
    assert "OPENAI" not in run and "docker.sock" not in run
    assert command_risk.gate([info.install_command, run], None) is None


@pytest.mark.parametrize("addition", [
    "    privileged: true\n", "    network_mode: host\n", "    cap_add: [SYS_ADMIN]\n",
    "    volumes: ['/var/run/docker.sock:/var/run/docker.sock']\n", "    volumes: ['~/.aws:/root/.aws']\n",
    "    volumes: ['../other:/x']\n", "    command: sh -c 'a && b'\n"])
def test_host_access_and_shell_commands_are_refused(tmp_path, addition):
    compose = ("services:\n  app:\n    build:\n      context: .\n      dockerfile: docker/local/app/Dockerfile\n"
               "    ports: ['8000:8000']\n" + addition)
    assert _repo(tmp_path, compose).run_command is None


def test_two_published_apps_are_ambiguous(tmp_path):
    service = "    build: {context: ., dockerfile: docker/local/app/Dockerfile}\n    ports: ['%d:8000']\n"
    assert _repo(tmp_path, f"services:\n  a:\n{service % 1000}  b:\n{service % 1001}").run_command is None
