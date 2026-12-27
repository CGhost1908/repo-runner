"""Fix #494: depodaki `ruby db_setup.rb` adimi Rack sunucusundan once calisir."""
import pytest

from backend.services import polyglot

# Gaeuly/shorty-api db_setup.rb, start.sh
SETUP = """require 'sequel'
require 'fileutils'
FileUtils.mkdir_p('db')
DB = Sequel.connect('sqlite://db/urls.db')
DB.create_table? :urls do
  primary_key :id
end
"""


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "Gemfile").write_text("source 'https://rubygems.org'\ngem 'sinatra'\ngem 'puma'\ngem 'sequel'\ngem 'sqlite3'\n", encoding="utf-8")
    (tmp_path / "config.ru").write_text("run App\n", encoding="utf-8")
    (tmp_path / "db_setup.rb").write_text(SETUP, encoding="utf-8")
    (tmp_path / "start.sh").write_text("bundle install\nruby db_setup.rb\nrackup\n", encoding="utf-8")
    return tmp_path


def _run(repo):
    return polyglot._plan(repo, 8315)["run"]


def test_setup_runs_before_the_server(repo):
    assert _run(repo).startswith("bundle exec ruby db_setup.rb && bundle exec puma")


@pytest.mark.parametrize("name,text", [("start.sh", "rackup\n"), ("db_setup.rb", SETUP + "DB.drop_table :urls\n"),
                                       ("db_setup.rb", SETUP.replace("sqlite://db/urls.db", "postgres://db.example.com/x"))])
def test_undeclared_destructive_or_server_db_script_is_not_run(repo, name, text):
    (repo / name).write_text(text, encoding="utf-8")
    assert "db_setup" not in _run(repo)
