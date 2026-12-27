"""Fix #239: Laravel generates a missing APP_KEY (never overwrites one) and migrates a compose-backed database once."""
from backend.services import polyglot

SERVE = "php artisan serve --host=0.0.0.0 --port=3000"
COMPOSE = "services:\n  mariadb:\n    image: 'mariadb:10.11'\n"


def _laravel(root, env_example, compose=None, dotenv=None):
    (root / "composer.json").write_text('{"require":{"php":"^8.2"}}', encoding="utf-8")
    (root / "artisan").write_text("<?php\n", encoding="utf-8")
    (root / ".env.example").write_text(env_example, encoding="utf-8")
    if compose:
        (root / "docker-compose.yml").write_text(compose, encoding="utf-8")
    if dotenv is not None:
        (root / ".env").write_text(dotenv, encoding="utf-8")


def test_empty_app_key_and_mariadb_sidecar(tmp_path):
    _laravel(tmp_path, "APP_KEY=\nDB_CONNECTION=mysql\nDB_HOST=mariadb\n", COMPOSE)  # OpenDominion/OpenDominion
    run = polyglot._plan(tmp_path, 3000)["run"]
    steps = run.split(" && ")
    assert steps[0] == "([ -f .env ] || cp .env.example .env)"
    assert steps[1].startswith("(php artisan key:generate --force")  # Fix #297: no runtime grep guard
    assert steps[2].startswith("(php artisan config:clear")  # Fix #615
    assert steps[3].startswith("(php artisan migrate --force || echo") and steps[4] == SERVE


def test_existing_key_is_never_regenerated(tmp_path):
    _laravel(tmp_path, "APP_KEY=\n", dotenv="APP_KEY=base64:abc\n")
    assert polyglot._plan(tmp_path, 3000)["run"] == SERVE
    assert polyglot._laravel_prepare(tmp_path) == []


def test_sqlite_or_no_sidecar_or_no_env_example_is_unchanged(tmp_path):
    _laravel(tmp_path, "APP_KEY=base64:x\nDB_CONNECTION=mysql\n")  # no compose sidecar -> no migrate
    assert polyglot._plan(tmp_path, 3000)["run"] == SERVE
    (tmp_path / "database").mkdir()
    (tmp_path / "database" / "database.sqlite").write_text("", encoding="utf-8")  # Fix #267: existing file -> untouched
    _laravel(tmp_path, "APP_KEY=base64:x\nDB_CONNECTION=sqlite\n", COMPOSE)
    assert polyglot._plan(tmp_path, 3000)["run"] == SERVE
    (tmp_path / ".env.example").unlink()
    assert polyglot._laravel_prepare(tmp_path) == []
