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
