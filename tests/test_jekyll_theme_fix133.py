"""Fix #133: Jekyll'i gemspec'te bildiren tema Jekyll olarak calistirilir."""
from backend.services import polyglot


def _w(root, rel, text):
    (root / rel).write_text(text, encoding="utf-8")


def test_theme_with_gemspec_dependency(tmp_path):
    # ItsPatrq/minimal-music-project
    _w(tmp_path, "Gemfile", 'source "https://rubygems.org"\ngemspec\ngem "kramdown-parser-gfm"\n')
    _w(tmp_path, "_config.yml", "title: x\n")
    _w(tmp_path, "theme.gemspec", 'Gem::Specification.new do |spec|\n  spec.add_runtime_dependency "jekyll", "~> 3.10"\nend\n')
    assert polyglot._plan(tmp_path, 4000)["framework"] == "jekyll"


def test_jekyll_plugin_in_gemfile(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "jekyll-feed"\n')
    _w(tmp_path, "_config.yml", "title: x\n")
    assert polyglot._plan(tmp_path, 4000)["framework"] == "jekyll"


def test_rack_app_without_config_yml_unchanged(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "sinatra"\ngem "jekyll-feed"\n')
    _w(tmp_path, "config.ru", "run App\n")
    assert polyglot._plan(tmp_path, 4000)["framework"] == "ruby_rack"
