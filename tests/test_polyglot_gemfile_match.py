"""Fix #89: Gemfile içinde yorum ve kısmi gem adı yerine tam gem bildirimi eşleştirme testleri."""
from pathlib import Path

from backend.services.polyglot import _has_gem, _plan

PORT = 4567


def _write(root: Path, files: dict[str, str]) -> Path:
    for name, body in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return root


def test_gemfile_double_quoted_rails_with_version_is_ruby_rails(tmp_path):
    plan = _plan(_write(tmp_path, {"Gemfile": 'source "https://rubygems.org"\ngem "rails", "~> 7.1"\n'}), PORT)
    assert plan["framework"] == "ruby_rails"
    assert plan["run"] == f"bundle exec rails server -b 0.0.0.0 -p {PORT}"


def test_gemfile_parenthesized_rails_is_ruby_rails(tmp_path):
    plan = _plan(_write(tmp_path, {"Gemfile": "source 'https://rubygems.org'\ngem('rails')\n"}), PORT)
    assert plan["framework"] == "ruby_rails"
    assert plan["run"] == f"bundle exec rails server -b 0.0.0.0 -p {PORT}"


def test_gemfile_github_pages_is_jekyll(tmp_path):
    plan = _plan(_write(tmp_path, {"Gemfile": 'source "https://rubygems.org"\ngem "github-pages"\n'}), PORT)
    assert plan["framework"] == "jekyll"
    assert plan["run"] == f"bundle exec jekyll serve --host 0.0.0.0 --port {PORT}"


def test_gemfile_partial_rails_gem_name_is_ruby_rack(tmp_path):
    gemfile = 'source "https://rubygems.org"\ngem "sinatra"\ngem "rails-html-sanitizer"\n'
    plan = _plan(_write(tmp_path, {"Gemfile": gemfile}), PORT)
    assert plan["framework"] == "ruby_rack"
    assert plan["run"] == f"bundle exec rackup -o 0.0.0.0 -p {PORT}"


def test_gemfile_partial_jekyll_gem_name_is_ruby_rack(tmp_path):
    gemfile = 'source "https://rubygems.org"\ngem "sinatra"\ngem "jekyll-seo-tag"\n'
    plan = _plan(_write(tmp_path, {"Gemfile": gemfile}), PORT)
    assert plan["framework"] == "ruby_rack"
    assert plan["run"] == f"bundle exec rackup -o 0.0.0.0 -p {PORT}"


def test_gemfile_inline_comment_not_matched_as_rails_or_jekyll(tmp_path):
    gemfile = 'source "https://rubygems.org"\ngem "sinatra" # not rails or jekyll\n'
    plan = _plan(_write(tmp_path, {"Gemfile": gemfile}), PORT)
    assert plan["framework"] == "ruby_rack"
    assert plan["run"] == f"bundle exec rackup -o 0.0.0.0 -p {PORT}"


def test_gemfile_without_rails_gem_but_with_bin_rails_is_ruby_rails(tmp_path):
    files = {
        "Gemfile": 'source "https://rubygems.org"\ngem "puma"\n',
        "bin/rails": "#!/usr/bin/env ruby\n",
    }
    plan = _plan(_write(tmp_path, files), PORT)
    assert plan["framework"] == "ruby_rails"
    assert plan["run"] == f"bundle exec rails server -b 0.0.0.0 -p {PORT}"


def test_gemfile_empty_or_comments_only_does_not_crash(tmp_path):
    plan_empty = _plan(_write(tmp_path / "empty", {"Gemfile": ""}), PORT)
    assert plan_empty["framework"] == "ruby_rack"

    plan_comments = _plan(_write(tmp_path / "comments", {"Gemfile": "# rails\n# jekyll\n"}), PORT)
    assert plan_comments["framework"] == "ruby_rack"


def test_has_gem_helper_case_insensitive_and_boundaries():
    assert _has_gem('GEM "RAILS", "~> 7.1"', "rails") is True
    assert _has_gem("  gem('jekyll')", "jekyll") is True
    assert _has_gem("gem 'rails-html-sanitizer'", "rails") is False
    assert _has_gem("# gem 'rails'", "rails") is False
    assert _has_gem("", "rails") is False
