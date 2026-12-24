"""Fix #493: DB_CONNECTION yazmayan Laravel deposu (GPS-Tracker) icin yan servis, PDO surucusu ve migrate."""
import pytest

from backend.services import polyglot, sidecars

# eusonlito/GPS-Tracker .env.example kesiti
ENV = """APP_KEY=
DB_HOST=127.0.0.1
DB_PORT=3306
DB_DATABASE=gpstracker
DB_USERNAME=
DB_PASSWORD=
QUEUE_CONNECTION=redis
CACHE_DRIVER=redis
REDIS_CLIENT=phpredis
REDIS_HOST=127.0.0.1
REDIS_PASSWORD=null
REDIS_PORT=6379
"""


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "database.php").write_text("<?php return [\n    'default' => env('DB_CONNECTION', 'mysql'),\n];", encoding="utf-8")
    (tmp_path / "artisan").write_text("", encoding="utf-8")
    (tmp_path / "composer.json").write_text('{"require": {"php": ">=8.2", "laravel/framework": "^13.0"}}', encoding="utf-8")
    (tmp_path / ".env.example").write_text(ENV, encoding="utf-8")
    (tmp_path / "docker").mkdir()
    (tmp_path / "docker" / "docker-compose.compatibility.yml").write_text("services:\n  app: {ports: ['80:80']}\n", encoding="utf-8")
    return tmp_path


def test_mysql_and_redis_with_generated_login(repo):
    mysql, redis = sidecars.infra_services(repo)
    env = dict(e.split("=", 1) for e in mysql["env"])
    assert env["MYSQL_DATABASE"] == "gpstracker" and env["MYSQL_USER"] == mysql["app_env"]["DB_USERNAME"]
    assert env["MYSQL_PASSWORD"] == mysql["app_env"]["DB_PASSWORD"] and redis["command"] == []


def test_plan_installs_the_drivers_and_migrates(repo):
    exts = polyglot._php_missing_exts(repo)
    assert {"pdo_mysql", "redis"} <= set(exts)
    steps = " && ".join(polyglot._laravel_prepare(repo))
    assert "key:generate" in steps and "migrate --force" in steps


def test_schema_dump_gets_its_client(repo):
    (repo / "database" / "schema").mkdir(parents=True)
    (repo / "database" / "schema" / "mysql-schema.sql").write_text("", encoding="utf-8")
    assert "mariadb-client" in " ".join(polyglot._laravel_prepare(repo))


@pytest.mark.parametrize("old,new", [("DB_HOST=127.0.0.1", "DB_HOST=db.example.com"), ("DB_PORT=3306", "DB_PORT=3310"),
                                     ("DB_HOST=127.0.0.1", "DB_CONNECTION=sqlite")])
def test_remote_other_port_or_sqlite_is_left_alone(repo, old, new):
    (repo / ".env.example").write_text(ENV.replace(old, new), encoding="utf-8")
    assert not any("mysql" in s["image"] for s in sidecars.infra_services(repo))


def test_filled_login_is_used_as_is(repo):
    (repo / ".env.example").write_text(ENV.replace("DB_USERNAME=", "DB_USERNAME=gps").replace("DB_PASSWORD=", "DB_PASSWORD=secret"), encoding="utf-8")
    mysql = sidecars.infra_services(repo)[0]
    assert "MYSQL_USER=gps" in mysql["env"] and "MYSQL_PASSWORD=secret" in mysql["env"] and mysql["app_env"] == {}


def test_null_redis_password_is_no_password(tmp_path):
    """Laravel `null` yazinca parola yoktur; `--requirepass null` uygulamayi NOAUTH ile dusururdu (#363)."""
    (tmp_path / ".env").write_text("REDIS_HOST=127.0.0.1\nREDIS_PASSWORD=null\n", encoding="utf-8")
    assert sidecars.infra_services(tmp_path)[0]["command"] == []
