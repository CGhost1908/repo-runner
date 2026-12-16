"""Fix #115: Gemfile/.ruby-version ile sabitlenen Ruby surumu Docker imaj etiketine yansir."""
import pytest

from backend.services import polyglot


@pytest.mark.parametrize("gemfile,ruby_version,expected", [
    ('source "https://rubygems.org"\nruby "3.4.10"\ngem "rails"\n', None, "ruby:3.4.10"),
    ("ruby '3.2'\ngem 'rails'\n", None, "ruby:3.2"),
    ('ruby "~> 3.2"\ngem "rails"\n', None, "ruby:3"),
    ('ruby file: ".ruby-version"\ngem "rails"\n', "ruby-3.3.6\n", "ruby:3.3.6"),
    ('gem "rails"\n', "3.1.4", "ruby:3.1.4"),
    ('gem "rails"\n', "jruby-9.4", "ruby:3"),
    ('gem "rails"\n', None, "ruby:3"),
])
def test_ruby_image_from_pins(tmp_path, gemfile, ruby_version, expected):
    (tmp_path / "Gemfile").write_text(gemfile, encoding="utf-8")
    if ruby_version is not None:
        (tmp_path / ".ruby-version").write_text(ruby_version, encoding="utf-8")
    assert polyglot._ruby_image(tmp_path) == expected


def test_rails_plan_uses_pinned_image(tmp_path):
    (tmp_path / "Gemfile").write_text('ruby "3.4.10"\ngem "rails", "~> 8.0"\n', encoding="utf-8")
    plan = polyglot._plan(tmp_path, 3000)
    assert plan["framework"] == "ruby_rails"
    assert plan["image"] == "ruby:3.4.10"


def test_stale_ruby_version_falls_back_to_dockerfile(tmp_path):
    # Fix #124 - OregonDigital/OD2: .ruby-version 2.5.5, BUNDLED WITH 2.6.8 (Ruby >= 3.1), Dockerfile ruby:3.2.2
    (tmp_path / "Gemfile").write_text("gem 'rails'\n", encoding="utf-8")
    (tmp_path / ".ruby-version").write_text("2.5.5\n", encoding="utf-8")
    (tmp_path / "Gemfile.lock").write_text("BUNDLED WITH\n   2.6.8\n", encoding="utf-8")
    (tmp_path / "Dockerfile").write_text("FROM ruby:3.2.2-slim-bookworm AS bundler\n", encoding="utf-8")
    assert polyglot._ruby_image(tmp_path) == "ruby:3.2.2"
    (tmp_path / "Dockerfile").unlink()
    assert polyglot._ruby_image(tmp_path) == "ruby:3"


def test_ruby_version_kept_when_bundler_compatible(tmp_path):
    (tmp_path / ".ruby-version").write_text("3.2.2\n", encoding="utf-8")
    (tmp_path / "Gemfile.lock").write_text("BUNDLED WITH\n   2.6.8\n", encoding="utf-8")
    assert polyglot._ruby_image(tmp_path) == "ruby:3.2.2"
    (tmp_path / "Gemfile.lock").write_text("BUNDLED WITH\n   2.1.4\n", encoding="utf-8")
    (tmp_path / ".ruby-version").write_text("2.5.5\n", encoding="utf-8")
    assert polyglot._ruby_image(tmp_path) == "ruby:2.5.5"
