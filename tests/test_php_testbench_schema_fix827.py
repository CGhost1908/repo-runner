"""Fix #827 (capell-app/capell): testbench.yaml `migrations:` bildirir ama build sqlite/goc kurmaz -> SchemaProbeFailedException."""
from backend.services import command_risk, php_package, polyglot

SERVE = ["Composer\\Config::disableProcessTimeout", "@build", "@php vendor/bin/testbench serve --ansi"]
CAPELL_YAML = ("laravel: '@testbench'\nenv:\n  APP_KEY: 'base64:x'\nmigrations:\n  - workbench/screenshot-migrations\n"
               "  - packages/core/database/migrations\nworkbench:\n  discovers:\n    config: true\n")
SQLITE = "(php vendor/bin/testbench workbench:create-sqlite-db || echo 'UYARI: sqlite dosyasi basarisiz, sunucu yine de baslatiliyor')"
MIGRATE = "(php vendor/bin/testbench migrate --force || echo 'UYARI: migrate basarisiz, sunucu yine de baslatiliyor')"


def _bench(root, yaml, build="@php vendor/bin/testbench workbench:build --ansi"):
    import json
    scripts = {"serve": SERVE, "build": build}
    (root / "composer.json").write_text(json.dumps({"type": "library", "scripts": scripts}), encoding="utf-8")
    (root / "testbench.yaml").write_text(yaml, encoding="utf-8")


def test_declared_migrations_get_sqlite_and_migrate_before_serve(tmp_path):
    _bench(tmp_path, CAPELL_YAML)
    run = php_package.workbench_run(tmp_path, 8301)
    assert run == (f"composer run --no-interaction build && {SQLITE} && {MIGRATE} && "
                   "php vendor/bin/testbench serve --host=0.0.0.0 --port=8301")
    assert "migrate:fresh" not in run
    assert command_risk.gate([None, run], None) is None


def test_no_migrations_key_keeps_the_548_command(tmp_path):  # waterline-biçimi: sinyal yok -> birebir eski
    _bench(tmp_path, "laravel: '@testbench'\nenv:\n  APP_URL: 'http://localhost:8000'\n")
    assert php_package.workbench_run(tmp_path, 8301) == (
        "composer run --no-interaction build && APP_URL=http://localhost:8301 php vendor/bin/testbench serve --host=0.0.0.0 --port=8301")


def test_repo_that_already_prepares_or_uses_another_driver_is_untouched(tmp_path):
    old = "composer run --no-interaction build && php vendor/bin/testbench serve --host=0.0.0.0 --port=8301"
    _bench(tmp_path, CAPELL_YAML + "  build:\n    - create-sqlite-db\n    - migrate:fresh\n")
    assert php_package.workbench_run(tmp_path, 8301) == old
    _bench(tmp_path, CAPELL_YAML, build="@php vendor/bin/testbench migrate --ansi")
    assert php_package.workbench_run(tmp_path, 8301) == old
    _bench(tmp_path, CAPELL_YAML.replace("APP_KEY: 'base64:x'", "DB_CONNECTION: 'mysql'"))
    assert php_package.workbench_run(tmp_path, 8301) == old


def test_artisan_laravel_apps_keep_their_own_prepare(tmp_path):  # GPS-Tracker ve project-real-estate biçimi
    (tmp_path / "composer.json").write_text('{"require":{"php":"^8.2"}}', encoding="utf-8")
    (tmp_path / "artisan").write_text("<?php\n", encoding="utf-8")
    (tmp_path / ".env.example").write_text("APP_KEY=base64:x\nDB_CONNECTION=sqlite\n", encoding="utf-8")
    (tmp_path / "testbench.yaml").write_text(CAPELL_YAML, encoding="utf-8")
    run = polyglot._plan(tmp_path, 3000)["run"]
    assert "testbench" not in run and run.endswith("php artisan serve --host=0.0.0.0 --port=3000")
    assert run.count("php artisan migrate --force") == 1
