"""Fix #252: Rails + postgresql adapter without host (unix socket) gets a local postgres sidecar and PG* env."""
from backend.services import polyglot, rails_pg_sidecar, sidecars

YML = "default: &default\n  adapter: postgresql\n  pool: 5\ndevelopment:\n  <<: *default\n  database: development\n"
SERVER = "bundle exec rails server -b 0.0.0.0 -p 3000"


def _rails(root, yml=YML, compose=None, lock="8.1.4.1"):
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "Gemfile").write_text("gem 'rails'\n", encoding="utf-8")
    (root / "Gemfile.lock").write_text(f"GEM\n  specs:\n    rails ({lock})\n", encoding="utf-8")
    (root / "config" / "database.yml").write_text(yml, encoding="utf-8")
    if compose:
        (root / "docker-compose.yml").write_text(compose, encoding="utf-8")


def test_hostless_postgres_gets_sidecar_and_pg_env(tmp_path):
    _rails(tmp_path)
    infra = sidecars.infra_services(tmp_path)
    assert [s["image"] for s in infra] == [rails_pg_sidecar.IMAGE]
    env = infra[0]["app_env"]
    assert env["PGHOST"] == "127.0.0.1" and env["PGUSER"] == "postgres" and env["PGPASSWORD"] == rails_pg_sidecar.LOCAL_PASSWORD
    assert "DATABASE_URL" not in env  # database.yml DATABASE_URL'e basvurmuyor
    assert f"POSTGRES_PASSWORD={rails_pg_sidecar.LOCAL_PASSWORD}" in infra[0]["env"]


def test_env_only_host_counts_and_database_url_is_set_only_when_referenced(tmp_path):
    _rails(tmp_path, YML + '  host: <%= ENV["DB_HOST"] %>\n  url: <%= ENV["DATABASE_URL"] %>\n')
    env = sidecars.infra_services(tmp_path)[0]["app_env"]
    assert env["DATABASE_URL"].startswith("postgres://postgres:") and "@127.0.0.1:5432/" in env["DATABASE_URL"]


def test_prepare_runs_once_before_server(tmp_path):
    _rails(tmp_path)
    run = polyglot._plan(tmp_path, 3000)["run"]
    assert run == f"{polyglot.RAILS_SERVER_DB_PREPARE} && {SERVER}" and run.count("rails db:prepare") == 1


def test_join_pod_passes_env_without_overriding_explicit_ones(tmp_path):
    _rails(tmp_path)
    infra = sidecars.infra_services(tmp_path)
    cmd = ["docker", "run", "-e", "PGUSER=mine", "-p", "3000:3000", "ruby:3", "sh", "-c", "x"]
    out = sidecars.join_pod(cmd, tmp_path, infra)
    assert "PGUSER=mine" in out and "PGUSER=postgres" not in out
    assert "PGHOST=127.0.0.1" in out and "PGPASSWORD=" + rails_pg_sidecar.LOCAL_PASSWORD in out


def test_no_change_for_literal_host_commented_host_other_adapter_or_compose(tmp_path):
    _rails(tmp_path, YML + "  host: db.internal\n")
    assert sidecars.infra_services(tmp_path) == []
    _rails(tmp_path, YML + "  # host: db.internal\n")
    assert len(sidecars.infra_services(tmp_path)) == 1  # yorum satiri host sayilmaz
    _rails(tmp_path, "default:\n  adapter: mysql2\n")
    assert sidecars.infra_services(tmp_path) == []
    _rails(tmp_path, compose="services:\n  database:\n    image: postgres:16-alpine\n")
    infra = sidecars.infra_services(tmp_path)
    assert len(infra) == 1 and "app_env" not in infra[0]  # #234-#239 compose yolu degismedi


def test_non_rails_directory_is_untouched(tmp_path):
    _rails(tmp_path)
    (tmp_path / "Gemfile").write_text("gem 'sinatra'\n", encoding="utf-8")
    assert sidecars.infra_services(tmp_path) == []
