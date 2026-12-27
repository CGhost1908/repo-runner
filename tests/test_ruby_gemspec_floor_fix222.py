"""Fix #222: gemspec `required_ruby_version = ">= X.Y"` varsayilan Ruby'den yeniyse resmi ruby:<X.Y> imaji.

Kanit: seuros/jsonrpc-rails, `Ruby >= 4.0 is required ... current Ruby version is = 3.3.14` (ruby:3.3 imaji).
Etiketler (salt-okuma `docker manifest inspect`, 2026-12-23): ruby:4.0 ve ruby:3.3 mevcut.
"""
import pytest

from backend.services import polyglot

DEFAULT = polyglot.RUBY_DEFAULT_IMAGE


def _repo(tmp_path, spec, gemfile="source 'https://rubygems.org'\ngemspec\ngem 'puma'\n", name="x.gemspec"):
    (tmp_path / "Gemfile").write_text(gemfile, encoding="utf-8")
    if spec is not None:
        (tmp_path / name).write_text(f"Gem::Specification.new do |spec|\n  {spec}\nend\n", encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("spec,expected", [
    ("spec.required_ruby_version = '>= 4.0'", "ruby:4.0"),
    ('spec.required_ruby_version = ">= 4.0.0"', "ruby:4.0"),
    ('spec.required_ruby_version = ">=4.0"', "ruby:4.0"),
    # varsayilan imaj zaten uyuyor: birebir ayni
    ("spec.required_ruby_version = '>= 3.3'", DEFAULT),
    ("spec.required_ruby_version = '>= 3.1.0'", DEFAULT),
    ("spec.required_ruby_version = '>= 2.7'", DEFAULT),
    # kati ayristirma: aralik, cok kisit, takma/degisken, bilinmeyen yeni surum -> varsayilan
    ("spec.required_ruby_version = '~> 4.0'", DEFAULT),
    ("spec.required_ruby_version = '>= 4.0', '< 5'", DEFAULT),
    ("spec.required_ruby_version = ['>= 4.0', '< 5']", DEFAULT),
    ("spec.required_ruby_version = '> 4.0'", DEFAULT),
    ("spec.required_ruby_version = RUBY_MIN", DEFAULT),
    ("spec.required_ruby_version = '>= 9.0'", DEFAULT),
    ("spec.required_ruby_version = '>= 4.1'", DEFAULT),
    ("spec.description = 'Needs Ruby 4.0+'", DEFAULT),
])
def test_gemspec_floor(tmp_path, spec, expected):
    assert polyglot._ruby_image(_repo(tmp_path, spec)) == expected


def test_requires_gemspec_directive_and_single_gemspec(tmp_path):
    spec = "spec.required_ruby_version = '>= 4.0'"
    assert polyglot._ruby_image(_repo(tmp_path, spec, gemfile="gem 'rails'\n")) == DEFAULT  # `gemspec` yonergesi yok
    (tmp_path / "Gemfile").write_text("gemspec\n", encoding="utf-8")
    (tmp_path / "b.gemspec").write_text(spec, encoding="utf-8")
    assert polyglot._ruby_image(tmp_path) == DEFAULT  # iki gemspec: belirsiz, dokunma


def test_no_gemspec_or_no_gemfile_unchanged(tmp_path):
    assert polyglot._ruby_image(tmp_path) == DEFAULT
    (tmp_path / "Gemfile").write_text("gemspec\n", encoding="utf-8")
    assert polyglot._ruby_image(tmp_path) == DEFAULT


def test_explicit_pins_win_over_gemspec(tmp_path):
    spec = "spec.required_ruby_version = '>= 4.0'"
    repo = _repo(tmp_path, spec, gemfile="ruby '3.2.4'\ngemspec\n")
    assert polyglot._ruby_image(repo) == "ruby:3.2.4"  # Fix #115 oncelikli
    (repo / "Gemfile").write_text("gemspec\n", encoding="utf-8")
    (repo / ".ruby-version").write_text("3.4.1\n", encoding="utf-8")
    assert polyglot._ruby_image(repo) == "ruby:3.4.1"


def test_jsonrpc_rails_plan_uses_ruby_4(tmp_path):
    repo = _repo(tmp_path, "spec.required_ruby_version = '>= 4.0'\n  spec.add_dependency 'rails', '>= 8.1'",
                 gemfile="gemspec\ngem 'puma'\n", name="jsonrpc-rails.gemspec")
    plan = polyglot._plan(repo, 3000)
    assert plan["image"] == "ruby:4.0"
