"""Fix #360: mariadb-client 11.8 (Debian trixie) ister TLS; Runner'in yerel yan servisi TLS sunmaz (RAWeb 1533:
`ERROR 2026 (HY000): TLS/SSL error: SSL is required, but the server does not support it`). Ag/Docker yok."""
from backend.services import polyglot


def _dump(root, name):
    p = root / "database" / "schema" / name
    p.parent.mkdir(parents=True)
    p.write_text("-- dump\n", encoding="utf-8")


def test_mariadb_client_gets_skip_ssl_config_after_install(tmp_path):
    _dump(tmp_path, "mysql-schema.sql")
    step = polyglot._laravel_schema_client_step(tmp_path, "DB_CONNECTION=mysql\n")
    assert step.index("install -y --no-install-recommends mariadb-client") < step.index("skip-ssl")
    assert "[client]" in step and "$HOME/.my.cnf" in step
    assert '"' not in step  # komut dizgesi cift tirnaksiz kalir (shlex yolu)
    assert "UYARI: mariadb-client kurulamadi" in step


def test_postgres_client_step_is_unchanged(tmp_path):
    _dump(tmp_path, "pgsql-schema.sql")
    step = polyglot._laravel_schema_client_step(tmp_path, "DB_CONNECTION=pgsql\n")
    assert step == ("(apt-get update && apt-get install -y --no-install-recommends postgresql-client"
                    " || echo 'UYARI: postgresql-client kurulamadi, migrate yine de deneniyor')")


def test_no_dump_means_no_step(tmp_path):
    assert polyglot._laravel_schema_client_step(tmp_path, "DB_CONNECTION=mysql\n") is None
