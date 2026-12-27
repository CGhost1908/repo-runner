"""Fix #289: Rails motorunda (bin/rails APP_PATH dummy) `rails db:prepare` tanimsiz; dummy db `db:migrate` ile hazirlanir."""
from backend.services import polyglot

BINSTUB = "APP_PATH = File.expand_path('../spec/dummy/config/application.rb', __dir__)\nrequire 'rails/engine/commands'\n"
SQLITE = "default:\n  adapter: sqlite3\n  database: storage/dev.sqlite3\n"
SERVE = "bundle exec rails server -b 0.0.0.0 -p 3000"


def test_engine_uses_db_migrate_not_db_prepare(tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "rails").write_text(BINSTUB, encoding="utf-8")
    (tmp_path / "Gemfile").write_text("gemspec\ngem 'rails'\n", encoding="utf-8")
    (tmp_path / "spec" / "dummy" / "config").mkdir(parents=True)
    (tmp_path / "spec" / "dummy" / "config" / "database.yml").write_text(SQLITE, encoding="utf-8")
    run = polyglot._plan(tmp_path, 3000)["run"]
    assert run == f"{polyglot.RAILS_ENGINE_DB_MIGRATE} && {SERVE}"
    assert "rails db:migrate" in run and "db:prepare" not in run and "|| echo" in run  # basarisizlik yalniz uyarir


def test_plain_rails_app_still_uses_db_prepare(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "database.yml").write_text(SQLITE, encoding="utf-8")
    (tmp_path / "Gemfile").write_text("gem 'rails'\n", encoding="utf-8")
    assert polyglot._plan(tmp_path, 3000)["run"] == f"bundle exec rails db:prepare && {SERVE}"
