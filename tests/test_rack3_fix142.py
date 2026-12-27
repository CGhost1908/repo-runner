"""Fix #142: Rack 3'te rackup ayri gem; Ruby gem kutuphanesi kapsam disi."""
from backend.services import polyglot


def _w(d, name, text):
    (d / name).write_text(text, encoding="utf-8")


def test_lockless_rack_app_uses_puma(tmp_path):
    # Gaeuly/shorty-api
    _w(tmp_path, "Gemfile", "source 'https://rubygems.org'\ngem 'sinatra'\ngem 'puma'\n")
    assert polyglot._rack_run(tmp_path, polyglot.read_text_any(tmp_path / "Gemfile"), 9000) == \
        "bundle exec puma -b tcp://0.0.0.0:9000"


def test_rack2_lock_or_rackup_gem_keeps_rackup(tmp_path):
    gem = "gem 'sinatra'\ngem 'puma'\n"
    _w(tmp_path, "Gemfile", gem)
    _w(tmp_path, "Gemfile.lock", "GEM\n  specs:\n    puma (6.0.0)\n    rack (2.2.8)\n")
    assert polyglot._rack_run(tmp_path, gem, 1).startswith("bundle exec rackup")
    assert polyglot._rack_run(tmp_path, gem + "gem 'rackup'\n", 1).startswith("bundle exec rackup")


def test_rack3_lock_with_thin_and_no_server(tmp_path):
    _w(tmp_path, "Gemfile.lock", "GEM\n  specs:\n    rack (3.1.0)\n    thin (1.8.2)\n")
    assert polyglot._rack_run(tmp_path, "gem 'sinatra'\n", 7) == "bundle exec thin start -a 0.0.0.0 -p 7"
    _w(tmp_path, "Gemfile.lock", "GEM\n  specs:\n    rack (3.1.0)\n")
    assert polyglot._rack_run(tmp_path, "gem 'sinatra'\n", 7).startswith("bundle exec rackup")


def test_ruby_gem_library(tmp_path):
    # IzumiSy/sinatra-validation
    _w(tmp_path, "Gemfile", "source 'https://rubygems.org'\nruby '3.3.3'\ngemspec\n")
    _w(tmp_path, "x.gemspec", "Gem::Specification.new do |s| s.name = 'x' end\n")
    (tmp_path / "lib").mkdir()
    assert polyglot._ruby_gem_library_reason(tmp_path)
    _w(tmp_path, "config.ru", "run App\n")
    assert polyglot._ruby_gem_library_reason(tmp_path) is None
