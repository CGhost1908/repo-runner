"""Fix #267: Laravel with DB_CONNECTION=sqlite and no database/database.sqlite creates it and migrates once."""
from backend.services import polyglot

SERVE = "php artisan serve --host=0.0.0.0 --port=3000"
STEP = ("([ -f database/database.sqlite ] || (mkdir -p database && touch database/database.sqlite && "
        "(php artisan migrate --force || echo 'UYARI: migrate basarisiz, sunucu yine de baslatiliyor')))")


def _laravel(root, env_example, sqlite_file=False):
    (root / "composer.json").write_text('{"require":{"php":"^8.2"}}', encoding="utf-8")
    (root / "artisan").write_text("<?php\n", encoding="utf-8")
    (root / ".env.example").write_text(env_example, encoding="utf-8")
    if sqlite_file:
        (root / "database").mkdir()
        (root / "database" / "database.sqlite").write_text("", encoding="utf-8")


def test_missing_sqlite_file_is_created_then_migrated(tmp_path):
    _laravel(tmp_path, "APP_KEY=base64:x\nDB_CONNECTION=sqlite\n# DB_DATABASE=laravel\n")  # project-real-estate-...
    assert polyglot._laravel_prepare(tmp_path) == [STEP]
    assert polyglot._plan(tmp_path, 3000)["run"] == f"{STEP} && {SERVE}"


def test_existing_sqlite_file_is_untouched(tmp_path):
    _laravel(tmp_path, "APP_KEY=base64:x\nDB_CONNECTION=sqlite\n", sqlite_file=True)
    assert polyglot._laravel_prepare(tmp_path) == []
    assert polyglot._plan(tmp_path, 3000)["run"] == SERVE


def test_custom_db_path_or_other_driver_is_unchanged(tmp_path):
    _laravel(tmp_path, "APP_KEY=base64:x\nDB_CONNECTION=sqlite\nDB_DATABASE=/data/app.db\n")
    assert polyglot._laravel_prepare(tmp_path) == []
    _laravel(tmp_path, "APP_KEY=base64:x\nDB_CONNECTION=mysql\n")
    assert polyglot._laravel_prepare(tmp_path) == []


def test_empty_app_key_step_precedes_sqlite_step(tmp_path):
    _laravel(tmp_path, "APP_KEY=\nDB_CONNECTION=sqlite\n")
    steps = polyglot._laravel_prepare(tmp_path)
    assert "key:generate" in steps[1] and steps[-1] == STEP
