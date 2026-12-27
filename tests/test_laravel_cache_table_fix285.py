"""Fix #285: CACHE_STORE=database without any `cache` table migration -> CACHE_STORE=array (migrate no longer dies)."""
from backend.services import polyglot

MIG_CACHE = "<?php\nSchema::create('cache', function ($t) {});\n"
MIG_OTHER = "<?php\nSchema::create('users', function ($t) {});\n"


def _laravel(root, env_example, migrations=None):
    (root / "composer.json").write_text('{"require":{"php":"^8.2"}}', encoding="utf-8")
    (root / "artisan").write_text("<?php\n", encoding="utf-8")
    (root / ".env.example").write_text(env_example, encoding="utf-8")
    for rel, body in (migrations or {}).items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")


ENV = "APP_KEY=base64:x\nDB_CONNECTION=sqlite\nCACHE_STORE=database\n"


def test_database_cache_without_cache_migration_uses_array(tmp_path):
    # project-real-estate: only users/sessions/permission migrations, in a module dir
    _laravel(tmp_path, ENV, {"modules/roles/database/migrations/2024_create_permission_tables.php": MIG_OTHER})
    assert polyglot.laravel_cache_env(tmp_path) == ("CACHE_STORE=array",)


def test_standard_cache_migration_keeps_database_store(tmp_path):
    _laravel(tmp_path, ENV, {"database/migrations/0001_01_01_000001_create_cache_table.php": MIG_CACHE})
    assert polyglot.laravel_cache_env(tmp_path) == ()


def test_cache_migration_inside_a_module_counts(tmp_path):
    _laravel(tmp_path, ENV, {"modules/x/database/migrations/2025_cache.php": MIG_CACHE})
    assert polyglot.laravel_cache_env(tmp_path) == ()


def test_vendor_migrations_are_ignored(tmp_path):
    _laravel(tmp_path, ENV, {"vendor/laravel/framework/migrations/cache.php": MIG_CACHE})
    assert polyglot.laravel_cache_env(tmp_path) == ("CACHE_STORE=array",)


def test_other_cache_stores_or_unset_are_unchanged(tmp_path):
    # laravel-fuse / waterline style: no database cache store -> no extra env, behaviour identical
    for body in ("APP_KEY=x\nCACHE_STORE=file\n", "APP_KEY=x\nCACHE_STORE=redis\n", "APP_KEY=x\nDB_CONNECTION=sqlite\n",
                 "APP_KEY=x\n# CACHE_STORE=database\n"):
        _laravel(tmp_path, body)
        assert polyglot.laravel_cache_env(tmp_path) == (), body


def test_no_env_file_is_unchanged(tmp_path):
    assert polyglot.laravel_cache_env(tmp_path) == ()


def test_prepare_steps_and_serve_command_are_untouched(tmp_path):
    # the #267 / #239 shell steps do not change; the fix only adds a container env var
    _laravel(tmp_path, ENV)
    before = polyglot._laravel_prepare(tmp_path)
    assert any("database.sqlite" in s for s in before)
    assert not any("CACHE_STORE" in s for s in before)
