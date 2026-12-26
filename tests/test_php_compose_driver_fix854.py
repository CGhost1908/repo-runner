"""Fix #854: PHP veritabani surucusu yalniz compose uygulama ortaminda bildirilmis (capell-app/capell b3a5fce)."""
import pytest

from backend.services import polyglot


def _repo(tmp_path, connection):
    (tmp_path / "composer.json").write_text('{"require": {"php": "^8.4"}}', encoding="utf-8")
    (tmp_path / "docker-compose.yml").write_text(
        f"services:\n  app:\n    build: .\n    environment:\n      DB_CONNECTION: '{connection}'\n  mysql:\n    image: mariadb:10.5\n",
        encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("connection, ext", [("${DB_CONNECTION:-mysql}", "pdo_mysql"), ("pgsql", "pdo_pgsql"), ("mariadb", "pdo_mysql")])
def test_driver_named_only_in_compose_is_installed(tmp_path, connection, ext):
    assert polyglot._php_missing_exts(_repo(tmp_path, connection)) == sorted([ext, "zip"])


def test_sqlite_needs_nothing_and_the_repo_env_file_wins(tmp_path):
    assert polyglot._php_missing_exts(_repo(tmp_path, "sqlite")) == []
    repo = _repo(tmp_path, "mysql")
    (repo / ".env.example").write_text("DB_CONNECTION=sqlite\n", encoding="utf-8")
    assert polyglot._php_missing_exts(repo) == []
