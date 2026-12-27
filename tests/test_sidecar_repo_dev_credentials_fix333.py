"""Fix #333: a DB sidecar follows the local dev login the repo itself declares (compose app env, config file, .env.example)."""
from pathlib import Path

from backend.services import sidecars

COMPOSE = """services:
  app:
    build: .
    environment:
      APP_ENV: docker
{app_env}  db:
    image: mysql:5.7.33
    environment:
      MYSQL_ROOT_PASSWORD: root
      MYSQL_DATABASE: other
"""
DB_YAML = """default:
  Driver: mysql
  Name: devdb
  Addr: {addr}
  UserName: root
  Password: {password}
"""


def _repo(tmp: Path, app_env: str = "", config: str | None = None, example: str | None = None) -> Path:
    (tmp / "docker-compose.yml").write_text(COMPOSE.format(app_env=app_env), encoding="utf-8")
    if config is not None:
        (tmp / "config" / "local").mkdir(parents=True)
        (tmp / "config" / "local" / "database.yaml").write_text(config, encoding="utf-8")
    if example is not None:
        (tmp / ".env.example").write_text(example, encoding="utf-8")
    return tmp


def _env(repo: Path) -> list[str]:
    return next(s["env"] for s in sidecars.infra_services(repo) if s["name"] == "db")


def test_compose_app_env_login_is_taken(tmp_path):
    env = _env(_repo(tmp_path, app_env="      DB_USER: appuser\n      DB_PASSWORD: apppass\n      DB_NAME: appdb\n"))
    assert {"MYSQL_USER=appuser", "MYSQL_PASSWORD=apppass", "MYSQL_DATABASE=appdb", "MYSQL_ROOT_PASSWORD=root"} <= set(env)
    assert "MYSQL_DATABASE=other" not in env


def test_config_file_root_login_is_taken(tmp_path):
    env = _env(_repo(tmp_path, config=DB_YAML.format(addr="localhost:3306", password="123456")))
    assert "MYSQL_ROOT_PASSWORD=123456" in env and "MYSQL_DATABASE=devdb" in env and "MYSQL_ROOT_PASSWORD=root" not in env


def test_env_example_login_is_taken(tmp_path):
    env = _env(_repo(tmp_path, example="DB_HOST=localhost\nDB_USERNAME=ex\nDB_PASSWORD=expw\nDB_DATABASE=exdb\n"))
    assert {"MYSQL_USER=ex", "MYSQL_PASSWORD=expw", "MYSQL_DATABASE=exdb"} <= set(env)


def test_no_declaration_leaves_env_and_auth_defaults_unchanged(tmp_path):
    svc = next(s for s in sidecars.infra_services(_repo(tmp_path)) if s["name"] == "db")
    assert svc["env"] == ["MYSQL_ROOT_PASSWORD=root", "MYSQL_DATABASE=other"] and svc["auth_defaults"] == []


def test_remote_unresolved_or_token_like_values_are_ignored(tmp_path):
    base = ["MYSQL_ROOT_PASSWORD=root", "MYSQL_DATABASE=other"]
    cases = [
        dict(config=DB_YAML.format(addr="db.example.com:3306", password="123456")),
        dict(config=DB_YAML.format(addr="localhost:3307", password="123456")),
        dict(config=DB_YAML.format(addr="localhost:3306", password="'${DB_PASS}'")),
        dict(config=DB_YAML.format(addr="localhost:3306", password="s3cr3tAbCdEfGhIjKlMnOpQrStUv")),
        dict(example="DB_HOST=prod.example.com\nDB_USERNAME=ex\nDB_PASSWORD=expw\n"),
        dict(example="DB_USERNAME=ex\nDB_PASSWORD=${SECRET}\n"),
        dict(app_env="      DB_USER: appuser\n      DB_PASSWORD: ${PW}\n"),
    ]
    for i, kw in enumerate(cases):
        d = tmp_path / str(i)
        d.mkdir()
        assert _env(_repo(d, **kw)) == base, kw


def test_postgres_login_from_example(tmp_path):
    (tmp_path / "docker-compose.yml").write_text("services:\n  pg:\n    image: postgres:16\n", encoding="utf-8")
    (tmp_path / ".env.example").write_text("POSTGRES_USER=u1\nPOSTGRES_PASSWORD=p1\nPOSTGRES_DB=d1\n", encoding="utf-8")
    env = next(s["env"] for s in sidecars.infra_services(tmp_path) if s["name"] == "pg")
    assert {"POSTGRES_USER=u1", "POSTGRES_PASSWORD=p1", "POSTGRES_DB=d1"} <= set(env)
