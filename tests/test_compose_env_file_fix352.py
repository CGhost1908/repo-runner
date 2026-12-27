"""Fix #352: compose `env_file` degerleri (activist: .env.dev) degisken kaynagi ve yerel uygulamanin baglanti ortami olur."""
from backend.services import sidecars

COMPOSE = """services:
  db:
    env_file:
      - .env.dev
    image: postgres:15
    environment:
      - POSTGRES_DB=${DATABASE_NAME}
      - POSTGRES_USER=${DATABASE_USER}
      - POSTGRES_PASSWORD=${DATABASE_PASSWORD}
    ports:
      - "${DATABASE_PORT}:${DATABASE_PORT}"
  backend:
    env_file: [.env.dev, ../outside.env]
    build: ./backend
"""
ENV_DEV = ('DATABASE_HOST=db\nDATABASE_NAME="app_db"\nDATABASE_USER="app_user"\nDATABASE_PORT="5432"\n'
           'DATABASE_PASSWORD=not-a-real-pass\nSECRET_KEY=abc\nEMAIL_HOST=mailhog\n')
DB = {"name": "db"}


def _repo(tmp_path):
    (tmp_path / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
    (tmp_path / ".env.dev").write_text(ENV_DEV, encoding="utf-8")
    return tmp_path


def test_env_file_values_skip_secrets_and_outside_files(tmp_path):
    (tmp_path / "repo").mkdir()
    repo = _repo(tmp_path / "repo")
    (tmp_path / "outside.env").write_text("DATABASE_USER=evil\n", encoding="utf-8")
    vals = sidecars.compose_env_file_values(repo)
    assert vals["DATABASE_USER"] == "app_user" and vals["DATABASE_PORT"] == "5432"
    assert "DATABASE_PASSWORD" not in vals and "SECRET_KEY" not in vals


def test_db_sidecar_gets_user_and_name_from_env_file(tmp_path):
    svc = sidecars.infra_services(_repo(tmp_path))[0]
    assert "POSTGRES_USER=app_user" in svc["env"] and "POSTGRES_DB=app_db" in svc["env"]
    assert not any(e.startswith("POSTGRES_PASSWORD=not-a-real") for e in svc["env"])  # secret never taken
    assert svc["port_pairs"] == [(5432, 5432)]


def test_native_app_receives_connection_keys_with_loopback_host(tmp_path):
    env = sidecars.compose_env_file_env(_repo(tmp_path), [DB], [])
    assert env == {"DATABASE_HOST": "127.0.0.1", "DATABASE_NAME": "app_db", "DATABASE_USER": "app_user",
                   "DATABASE_PORT": "5432"}


def test_keys_the_app_defines_itself_are_left_alone(tmp_path):
    repo = _repo(tmp_path)
    (repo / ".env").write_text("DATABASE_USER=mine\n", encoding="utf-8")
    env = sidecars.compose_env_file_env(repo, [DB], [repo / ".env"])
    assert "DATABASE_USER" not in env and env["DATABASE_NAME"] == "app_db"


def test_no_env_file_or_no_sidecar_changes_nothing(tmp_path):
    (tmp_path / "docker-compose.yml").write_text("services:\n  db:\n    image: postgres:15\n", encoding="utf-8")
    assert sidecars.compose_env_file_values(tmp_path) == {}
    assert sidecars.compose_env_file_env(_repo(tmp_path), [], []) == {}
