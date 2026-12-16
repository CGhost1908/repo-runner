"""Fix #130: yalniz SQLite kullanan Rails >= 6 uygulamasinda sunucudan once db:prepare."""
from backend.services import polyglot


def _rails(root, db_yml, lock_ver="8.1.4.1"):
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "Gemfile").write_text("gem 'rails'\n", encoding="utf-8")
    if lock_ver:
        (root / "Gemfile.lock").write_text(f"GEM\n  specs:\n    rails ({lock_ver})\n", encoding="utf-8")
    (root / "config" / "database.yml").write_text(db_yml, encoding="utf-8")


SQLITE = "default: &default\n  adapter: sqlite3\ndevelopment:\n  <<: *default\n  database: storage/dev.sqlite3\n"


def test_sqlite_rails_runs_db_prepare_first(tmp_path):
    # ilkertoklu/rokapi
    _rails(tmp_path, SQLITE)
    plan = polyglot._plan(tmp_path, 3000)
    assert plan["run"] == "bundle exec rails db:prepare && bundle exec rails server -b 0.0.0.0 -p 3000"


def test_erb_adapter_defaulting_to_sqlite(tmp_path):
    # sh1nj1/collavre
    _rails(tmp_path, '<% adapter = ENV["DATABASE_URL"].to_s.then { |u| u.empty? ? "sqlite3" : URI.parse(u).scheme } %>\n'
                     "default: &default\n  adapter: <%= adapter %>\n")
    assert polyglot._rails_sqlite_prepare(tmp_path)


def test_postgres_old_rails_and_erb_without_default_are_untouched(tmp_path):
    _rails(tmp_path, "default: &default\n  adapter: postgresql\n")
    assert not polyglot._rails_sqlite_prepare(tmp_path)
    _rails(tmp_path, "default: &default\n  adapter: <%= ENV['DB_ADAPTER'] %>\n")
    assert not polyglot._rails_sqlite_prepare(tmp_path)
    _rails(tmp_path, SQLITE, lock_ver="5.2.8")
    assert not polyglot._rails_sqlite_prepare(tmp_path)
