"""Fix #238: PostgreSQL/MySQL Rails with a compose-declared database runs db:prepare once before the server."""
from backend.services import polyglot

PG = "default: &default\n  adapter: postgresql\ndevelopment:\n  <<: *default\n  database: app_dev\n"
COMPOSE = "services:\n  database:\n    image: postgres:16-alpine\n"
SERVER = "bundle exec rails server -b 0.0.0.0 -p 3000"


def _rails(root, db_yml=PG, compose=COMPOSE, lock_ver="8.1.4.1"):
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "Gemfile").write_text("gem 'rails'\n", encoding="utf-8")
    (root / "Gemfile.lock").write_text(f"GEM\n  specs:\n    rails ({lock_ver})\n", encoding="utf-8")
    (root / "config" / "database.yml").write_text(db_yml, encoding="utf-8")
    if compose:
        (root / "docker-compose.yml").write_text(compose, encoding="utf-8")


def test_postgres_with_compose_sidecar_prepares_once_then_serves(tmp_path):
    _rails(tmp_path)  # openSUSE/osem
    run = polyglot._plan(tmp_path, 3000)["run"]
    assert run.startswith(polyglot.RAILS_SERVER_DB_PREPARE + " && ") and run.endswith(SERVER)
    assert run.count("rails db:prepare") == 1


def test_mysql_adapter_also_prepares(tmp_path):
    _rails(tmp_path, "default: &default\n  adapter: mysql2\n", "services:\n  db:\n    image: mariadb:10\n")
    assert polyglot._rails_server_db_prepare(tmp_path)


def test_without_sidecar_or_old_rails_or_sqlite_behaviour_is_unchanged(tmp_path):
    # sabit host: yan servis kurulmaz (hostsuz postgresql icin bkz. Fix #252)
    _rails(tmp_path, PG + "  host: db.internal\n", compose=None)
    assert polyglot._plan(tmp_path, 3000)["run"] == SERVER
    _rails(tmp_path, lock_ver="5.2.8")
    assert not polyglot._rails_server_db_prepare(tmp_path)
    _rails(tmp_path, "default: &default\n  adapter: sqlite3\n")
    assert polyglot._plan(tmp_path, 3000)["run"] == "bundle exec rails db:prepare && " + SERVER  # Fix #130 path
