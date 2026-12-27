"""Fix #601: `.env`yi surec ortaminin ustune yazan uygulama yan servisi 127.0.0.1'de bulur (Monamoxie/metton-app 63cc551)."""
import asyncio

import pytest

from backend.api import routes
from backend.services import dotenv_override as do

MANAGE = """    if os.environ.get("PROJECT_ENV") != "production":
        env_file = root_dir / ".env"
        if env_file.exists():
            dotenv.read_dotenv(env_file, override=True)
"""
ENV = ('PROJECT_NAME=Metton\nDB_ENGINE="django.db.backends.postgresql"\nDB_NAME=example_db\nDB_HOST=postgres\nDB_PORT=5432\n'
       "DB_HOST_PORT=5434\nDB_USER=example_user\nDB_PASSWORD=example_password\n")
COMPOSE = """services:
  postgres:
    image: postgres:latest
    ports: ["${DB_HOST_PORT:-5434}:5432"]
    environment: {POSTGRES_DB: "${DB_NAME}", POSTGRES_USER: "${DB_USER}", POSTGRES_PASSWORD: "${DB_PASSWORD}"}
  python:
    build: {context: ., dockerfile: ./.docker/Dockerfile.python}
    env_file: [.env]
    depends_on: [postgres]
"""


@pytest.fixture
def repo(tmp_path):
    api = tmp_path / "src" / "api"
    api.mkdir(parents=True)
    (api / "manage.py").write_text(MANAGE, encoding="utf-8")
    (tmp_path / ".env").write_text(ENV, encoding="utf-8")
    (tmp_path / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
    return tmp_path


def _start(repo, monkeypatch, moved):
    logs = []
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda *a: True)
    monkeypatch.setattr(routes.sidecars, "start_pod", lambda *a: ["pod"])
    monkeypatch.setattr(routes.sidecars, "port_overrides", lambda names: moved)
    monkeypatch.setattr(routes.process_runner, "track_containers", lambda *a: None)
    cmd = asyncio.run(routes._start_sidecars_if_needed(["python", "manage.py", "runserver"], "r", repo / "src" / "api", repo, logs.append))
    return cmd, logs


def test_sidecar_address_reaches_the_env_file(repo, monkeypatch):
    # Fix #673: tasinan port derleme tarafindaki degil YAYIMLANAN (compose'un ana makine tarafi, 5434) porttur
    cmd, logs = _start(repo, monkeypatch, {5434: 56356})
    env = routes.sidecars.read_dotenv(repo / ".env")
    assert "DB_HOST=127.0.0.1" in cmd and env["DB_HOST"] == "127.0.0.1" and env["DB_PORT"] == "56356"
    assert env["DB_PASSWORD"] == "example_password" and any("Fix #601" in ln for ln in logs)
    _start(repo, monkeypatch, {5434: 60000})                       # sonraki kosu: eski port kalmaz
    assert routes.sidecars.read_dotenv(repo / ".env")["DB_PORT"] == "60000"
    do.restore(repo, repo / "src" / "api")
    assert (repo / ".env").read_text(encoding="utf-8") == ENV


def test_env_file_is_untouched_without_override(repo, monkeypatch):
    (repo / "src" / "api" / "manage.py").write_text("load_dotenv(env_file)\n", encoding="utf-8")
    cmd, _ = _start(repo, monkeypatch, {5434: 56356})
    assert "DB_HOST=127.0.0.1" in cmd and (repo / ".env").read_text(encoding="utf-8") == ENV


@pytest.mark.parametrize("text,hit", [("load_dotenv(find_dotenv(), override=True)", True), ("load_dotenv(override=False)", False),
                                      ("dotenv.config({ path: '.env', override: true })", True), ("dotenv.config()", False)])
def test_signature(tmp_path, text, hit):
    (tmp_path / ("a.js" if "config" in text else "a.py")).write_text(text, encoding="utf-8")
    assert do.overrides_process_env(tmp_path) is hit


def test_unmoved_published_port_is_given_not_the_container_port_fix673(repo, monkeypatch):
    """compose ana makine portu 5434, `.env` DB_PORT=5432 (konteyner): uygulama 5434'e baglanmali (metton-app 95366e3.log:620)."""
    cmd, _ = _start(repo, monkeypatch, {})
    assert "DB_PORT=5434" in cmd and routes.sidecars.read_dotenv(repo / ".env")["DB_PORT"] == "5434"
