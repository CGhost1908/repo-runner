"""Fix #270: Rails copies a single database.yml template in the container and prepares the DB (also for dummy-app engines)."""
from backend.services import polyglot

SERVE = "bundle exec rails server -b 0.0.0.0 -p 3000"
PREPARE = polyglot.RAILS_SERVER_DB_PREPARE
SQLITE = "sqlite3: &sqlite3\n  adapter: sqlite3\ndevelopment:\n  <<: *sqlite3\n  database: db/development.sqlite3\n"
BINSTUB = ('APP_PATH = File.expand_path("../spec/dummy/config/application.rb", __dir__)\n'
           'ENGINE_ROOT = File.expand_path("..", __dir__)\nrequire "rails/all"\n')


def _rails(root, lock_ver="8.1.4.1"):
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "Gemfile").write_text("gem 'rails'\n", encoding="utf-8")
    (root / "Gemfile.lock").write_text(f"GEM\n  specs:\n    rails ({lock_ver})\n", encoding="utf-8")


def test_single_sample_is_copied_in_container_then_prepared(tmp_path):  # lobsters/lobsters
    _rails(tmp_path)
    (tmp_path / "config" / "database.yml.sample").write_text(SQLITE, encoding="utf-8")
    run = polyglot._plan(tmp_path, 3000)["run"]
    assert run == ("([ -f config/database.yml ] || cp config/database.yml.sample config/database.yml) && "
                   f"{PREPARE} && {SERVE}")
    assert not (tmp_path / "config" / "database.yml").exists()  # the repo checkout is not touched


def test_example_suffix_and_ambiguous_templates(tmp_path):
    _rails(tmp_path)
    (tmp_path / "config" / "database.yml.example").write_text(SQLITE, encoding="utf-8")
    assert "cp config/database.yml.example config/database.yml" in polyglot._plan(tmp_path, 3000)["run"]
    (tmp_path / "config" / "database.yml.sample").write_text(SQLITE, encoding="utf-8")
    assert polyglot._plan(tmp_path, 3000)["run"] == SERVE  # two candidates -> unchanged


def test_non_sqlite_template_old_rails_or_existing_yml_unchanged(tmp_path):
    _rails(tmp_path)
    (tmp_path / "config" / "database.yml.sample").write_text("default:\n  adapter: postgresql\n", encoding="utf-8")
    assert polyglot._plan(tmp_path, 3000)["run"] == SERVE
    (tmp_path / "config" / "database.yml.sample").write_text(SQLITE, encoding="utf-8")
    _rails(tmp_path, lock_ver="5.2.8")
    assert polyglot._plan(tmp_path, 3000)["run"] == SERVE
    _rails(tmp_path)
    (tmp_path / "config" / "database.yml").write_text(SQLITE, encoding="utf-8")
    assert polyglot._plan(tmp_path, 3000)["run"] == f"bundle exec rails db:prepare && {SERVE}"  # #130 path, no cp


def _engine(root, with_dummy_yml=True, binstub=BINSTUB):
    (root / "bin").mkdir()
    (root / "bin" / "rails").write_text(binstub, encoding="utf-8")
    (root / "Gemfile").write_text("gemspec\ngem 'rails'\n", encoding="utf-8")
    (root / "alchemy.gemspec").write_text("Gem::Specification.new\n", encoding="utf-8")
    if with_dummy_yml:
        (root / "spec" / "dummy" / "config").mkdir(parents=True)
        (root / "spec" / "dummy" / "config" / "database.yml").write_text(SQLITE, encoding="utf-8")


def test_engine_with_dummy_database_yml_prepares_dummy_db(tmp_path):  # AlchemyCMS/alchemy_cms
    _engine(tmp_path)
    assert polyglot._rails_engine_dummy_prepare(tmp_path)
    # Fix #289: motor binstub'inda `rails db:prepare` yok (alchemy_cms: Unrecognized command), dummy db db:migrate ile hazirlanir
    run = polyglot._plan(tmp_path, 3000)["run"]
    assert run == f"{polyglot.RAILS_ENGINE_DB_MIGRATE} && {SERVE}" and "db:prepare" not in run


def test_engine_without_dummy_config_or_plain_binstub_unchanged(tmp_path):
    _engine(tmp_path, with_dummy_yml=False)
    assert not polyglot._rails_engine_dummy_prepare(tmp_path)
    (tmp_path / "bin" / "rails").write_text("#!/usr/bin/env ruby\nrequire 'bundler/setup'\n", encoding="utf-8")
    assert not polyglot._rails_engine_dummy_prepare(tmp_path)
