"""Madde 10l (kod degisikligi gerekmedi): Rails 8 coklu-DB database.yml (yshmarov/moneygun: development primary+cable, production url ERB) icin #252 yolu.

Son moneygun denemesi (1e85954) #252'den ONCE alindi; bu test kuralin gercek moneygun yapisinda devreye girdigini kanitlar:
PostgreSQL yan servisi, PGHOST/PGUSER/PGPASSWORD, DATABASE_URL (yml basvuruyor) ve sunucudan once tek `db:prepare`."""
from backend.services import polyglot, rails_pg_sidecar, sidecars

MONEYGUN_YML = '''# PostgreSQL. Versions 9.3 and up are supported.
default: &default
  adapter: postgresql
  encoding: unicode
  max_connections: <%= ENV.fetch("DB_POOL", 50) %>

development:
  primary: &primary_development
    <<: *default
    database: moneygun_development
  cable:
    <<: *primary_development
    database: moneygun_development_cable
    migrations_paths: db/cable_migrate

  # Connect on a TCP socket. Omitted by default since the client uses a domain socket.
  #host: localhost

test:
  <<: *default
  database: moneygun_test

production:
  primary: &primary_production
    <<: *default
    url: <%= ENV.fetch("DATABASE_URL", "") %>
    checkout_timeout: 5
    variables:
      statement_timeout: <%= ENV.fetch("DB_STATEMENT_TIMEOUT", "15s") %>
'''


def _moneygun(root):
    (root / "config").mkdir(parents=True)
    (root / "Gemfile").write_text('source "https://rubygems.org"\ngem "rails", "~> 8.1"\ngem "pg"\n', encoding="utf-8")
    (root / "Gemfile.lock").write_text("GEM\n  specs:\n    rails (8.1.4.1)\n", encoding="utf-8")
    (root / "config" / "database.yml").write_text(MONEYGUN_YML, encoding="utf-8")


def test_multidb_yml_gets_postgres_sidecar_with_pg_env_and_database_url(tmp_path):
    _moneygun(tmp_path)
    infra = sidecars.infra_services(tmp_path)
    assert [s["image"] for s in infra] == [rails_pg_sidecar.IMAGE]
    env = infra[0]["app_env"]
    assert env["PGHOST"] == "127.0.0.1" and env["PGUSER"] == "postgres" and env["PGPASSWORD"]
    assert "@127.0.0.1:5432/" in env["DATABASE_URL"]  # production url: ENV.fetch("DATABASE_URL", "")


def test_multidb_prepare_runs_before_server(tmp_path):
    _moneygun(tmp_path)
    run = polyglot._plan(tmp_path, 3000)["run"]
    assert run.count("rails db:prepare") == 1 and run.index("db:prepare") < run.index("rails server")
