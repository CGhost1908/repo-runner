"""Fix #120: eski Ruby imajinda Gemfile.lock'un istedigi Bundler 2 surumu once kurulur."""
import pytest

from backend.services import polyglot

LOCK = "GEM\n  specs:\n\nPLATFORMS\n  ruby\n\nBUNDLED WITH\n   {ver}\n"


@pytest.mark.parametrize("ver,image,expected", [
    ("2.1.4", "ruby:2.5.5", "gem install bundler -v 2.1.4 --no-document && bundle install"),
    ("2.3.26", "ruby:2.6", "gem install bundler -v 2.3.26 --no-document && bundle install"),
    ("2.5.3", "ruby:3.3.6", "bundle install"),
    ("1.17.3", "ruby:2.5.5", "bundle install"),
    ("2.1.4", "ruby:3", "bundle install"),
])
def test_bundle_install(tmp_path, ver, image, expected):
    (tmp_path / "Gemfile.lock").write_text(LOCK.format(ver=ver), encoding="utf-8")
    assert polyglot._bundle_install(tmp_path, image) == expected


def test_without_lockfile(tmp_path):
    assert polyglot._bundle_install(tmp_path, "ruby:2.5.5") == "bundle install"


def test_rails_plan_on_old_ruby_installs_bundler(tmp_path):
    # OregonDigital/OD2: ruby 2.5.5 + BUNDLED WITH 2.x
    (tmp_path / "Gemfile").write_text("ruby '2.5.5'\ngem 'rails', '~> 5.2'\n", encoding="utf-8")
    (tmp_path / "Gemfile.lock").write_text(LOCK.format(ver="2.1.4"), encoding="utf-8")
    plan = polyglot._plan(tmp_path, 3000)
    assert plan["image"] == "ruby:2.5.5"
    assert plan["install"].startswith("gem install bundler -v 2.1.4")
