"""Fix #272: a MySQL/MariaDB sidecar follows the root login of the app's own config file (file beats env in the app)."""
from pathlib import Path

from backend.services import sidecars

COMPOSE = """services:
  weave:
    build: .
    environment:
      - DB_HOST=mysql
      - DB_USERNAME=weave_user
      - DB_PASSWORD=${DB_PASSWORD:-default_password}
  mysql:
    image: mysql:8.0
    environment:
      - MYSQL_ROOT_PASSWORD=${MYSQL_ROOT_PASSWORD:-root_password}
      - MYSQL_DATABASE=weave
      - MYSQL_USER=weave_user
      - MYSQL_PASSWORD=${DB_PASSWORD:-default_password}
"""
CONFIG = """database:
  driver: mysql
  host: localhost
  port: 3306
  username: root
  password: "123456"
  dbname: weave
"""


def _repo(tmp_path: Path, config: str | None = CONFIG, compose: str = COMPOSE) -> Path:
    (tmp_path / "docker-compose.yaml").write_text(compose, encoding="utf-8")
    if config is not None:
        (tmp_path / "config").mkdir()
        (tmp_path / "config" / "config.yaml").write_text(config, encoding="utf-8")
    return tmp_path


def _mysql_env(repo: Path) -> list[str]:
    return next(s["env"] for s in sidecars.infra_services(repo) if s["name"] == "mysql")


def test_root_password_follows_the_config_file(tmp_path):
    env = _mysql_env(_repo(tmp_path))
    assert "MYSQL_ROOT_PASSWORD=123456" in env and "MYSQL_ROOT_PASSWORD=root_password" not in env
    assert "MYSQL_USER=weave_user" in env and "MYSQL_PASSWORD=default_password" in env  # env-honoring apps still log in


def test_no_config_file_leaves_the_sidecar_untouched(tmp_path):
    assert "MYSQL_ROOT_PASSWORD=root_password" in _mysql_env(_repo(tmp_path, config=None))


def test_remote_host_non_root_or_other_port_is_ignored(tmp_path):
    for cfg in (CONFIG.replace("localhost", "db.example.com"), CONFIG.replace("root", "weave"),
                CONFIG.replace("3306", "3307"), CONFIG.replace("mysql", "postgres"),
                CONFIG.replace('"123456"', '""')):
        d = tmp_path / str(abs(hash(cfg)))
        d.mkdir()
        assert "MYSQL_ROOT_PASSWORD=root_password" in _mysql_env(_repo(d, cfg)), cfg


def test_app_service_logging_in_as_root_keeps_compose_password(tmp_path):
    compose = COMPOSE.replace("DB_USERNAME=weave_user", "DB_USERNAME=root")
    assert "MYSQL_ROOT_PASSWORD=root_password" in _mysql_env(_repo(tmp_path, compose=compose))


def test_passwordless_compose_service_gets_the_config_password_not_the_empty_default(tmp_path):
    compose = "services:\n  db:\n    image: mariadb:11\n"
    svc = sidecars.infra_services(_repo(tmp_path, compose=compose))[0]
    assert "MARIADB_ROOT_PASSWORD=123456" in svc["env"] and "MARIADB_DATABASE=weave" in svc["env"]
    assert not any("ALLOW_EMPTY" in e for e in svc["env"])
