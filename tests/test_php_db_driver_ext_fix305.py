"""Fix #305: DB_CONNECTION mysql/mariadb/pgsql adds pdo_mysql/pdo_pgsql to the install-php-extensions list."""
import json

from backend.services import polyglot


def _composer(d, exts=("intl",)):
    (d / "composer.json").write_text(json.dumps({"require": {f"ext-{e}": "*" for e in exts}}), encoding="utf-8")


def test_mysql_env_example_adds_pdo_mysql(tmp_path):
    _composer(tmp_path)
    (tmp_path / ".env.example").write_text("APP_NAME=x\nDB_CONNECTION=mysql\n", encoding="utf-8")
    assert polyglot._php_missing_exts(tmp_path) == ["intl", "pdo_mysql", "zip"]
    assert "install-php-extensions intl pdo_mysql zip @composer" in polyglot._plan(tmp_path, 9000)["install"]


def test_mariadb_and_quoted_value(tmp_path):
    _composer(tmp_path)
    (tmp_path / ".env").write_text('DB_CONNECTION="mariadb"\n', encoding="utf-8")
    assert "pdo_mysql" in polyglot._php_missing_exts(tmp_path)


def test_pgsql_adds_pdo_pgsql(tmp_path):
    _composer(tmp_path)
    (tmp_path / ".env.example").write_text("DB_CONNECTION=pgsql\n", encoding="utf-8")
    assert polyglot._php_missing_exts(tmp_path) == ["intl", "pdo_pgsql", "zip"]


def test_dotenv_wins_over_example(tmp_path):
    _composer(tmp_path)
    (tmp_path / ".env").write_text("DB_CONNECTION=sqlite\n", encoding="utf-8")
    (tmp_path / ".env.example").write_text("DB_CONNECTION=mysql\n", encoding="utf-8")
    assert polyglot._php_missing_exts(tmp_path) == ["intl", "zip"]


def test_sqlite_commented_or_absent_keeps_list(tmp_path):
    _composer(tmp_path)
    assert polyglot._php_missing_exts(tmp_path) == ["intl", "zip"]
    (tmp_path / ".env.example").write_text("DB_CONNECTION=sqlite\n# DB_CONNECTION=mysql\n", encoding="utf-8")
    assert polyglot._php_missing_exts(tmp_path) == ["intl", "zip"]


def test_already_listed_not_duplicated(tmp_path):
    _composer(tmp_path, ("intl", "pdo_mysql"))
    (tmp_path / ".env.example").write_text("DB_CONNECTION=mysql\n", encoding="utf-8")
    assert polyglot._php_missing_exts(tmp_path) == ["intl", "pdo_mysql", "zip"]


def test_no_missing_exts_keeps_composer_image(tmp_path):
    _composer(tmp_path, ("json",))
    (tmp_path / ".env.example").write_text("DB_CONNECTION=mysql\n", encoding="utf-8")
    assert polyglot._php_missing_exts(tmp_path) == []
    assert polyglot._plan(tmp_path, 9000)["image"] == "composer:2"
