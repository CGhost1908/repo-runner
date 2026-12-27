"""Fix #346: a Laravel repo that ships `database/schema/<driver>-schema.sql` needs the DB command-line client in the php
container before `artisan migrate` (RAWeb: `sh: 1: mariadb: not found`). Offline: tmp_path files only."""
from backend.services import polyglot

COMPOSE = "services:\n  mariadb:\n    image: 'mariadb:10.11'\n"
SERVE = "php artisan serve --host=0.0.0.0 --port=3000"


def _laravel(root, env_example, compose=COMPOSE, dumps=()):
    (root / "composer.json").write_text('{"require":{"php":"^8.2"}}', encoding="utf-8")
    (root / "artisan").write_text("<?php\n", encoding="utf-8")
    (root / ".env.example").write_text(env_example, encoding="utf-8")
    (root / "docker-compose.yml").write_text(compose, encoding="utf-8")
    for name in dumps:
        p = root / "database" / "schema" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("-- dump\n", encoding="utf-8")


def test_mysql_dump_installs_client_before_migrate(tmp_path):
    _laravel(tmp_path, "APP_KEY=base64:x\nDB_CONNECTION=mysql\n", dumps=["mysql-schema.sql", "sqlite-schema.sql"])
    steps = polyglot._plan(tmp_path, 3000)["run"].split(" && ")
    assert steps[0] == ("(apt-get update && apt-get install -y --no-install-recommends mariadb-client"
                        " || echo 'UYARI: mariadb-client kurulamadi, migrate yine de deneniyor')") or \
        "mariadb-client" in " && ".join(steps[:2])
    run = " && ".join(steps)
    assert run.index("mariadb-client") < run.index("php artisan migrate --force")
    assert '"' not in polyglot._laravel_schema_client_step(tmp_path, "DB_CONNECTION=mysql\n")


def test_pgsql_uses_postgresql_client(tmp_path):
    _laravel(tmp_path, "APP_KEY=base64:x\nDB_CONNECTION=pgsql\n", "services:\n  db:\n    image: postgres:16\n",
             dumps=["pgsql-schema.sql"])
    assert "postgresql-client" in polyglot._plan(tmp_path, 3000)["run"]


def test_no_dump_for_driver_or_no_sidecar_leaves_plan_unchanged(tmp_path):
    _laravel(tmp_path, "APP_KEY=base64:x\nDB_CONNECTION=mysql\n", dumps=["sqlite-schema.sql"])  # other driver's dump
    run = polyglot._plan(tmp_path, 3000)["run"]
    assert "-client" not in run and run == f"(php artisan migrate --force || echo 'UYARI: migrate basarisiz, sunucu yine de baslatiliyor') && {SERVE}"
    assert polyglot._laravel_schema_client_step(tmp_path, "DB_CONNECTION=sqlite\n") is None
