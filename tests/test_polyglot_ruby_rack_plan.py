"""Fix #88: Ruby/Rack plan of polyglot._plan.

Before the fix the `if sinatra_rb else rackup` part sat inside a trailing comment, so a
Gemfile-less repo with only config.ru got `ruby -I . None -o 0.0.0.0 -p <port>`.
_plan only inspects files (no shutil.which / subprocess), so these tests need no installed tools.
"""
from pathlib import Path

import pytest

from backend.services.polyglot import _plan

PORT = 4567
SINATRA_APP = "require 'sinatra'\nget('/') { 'hi' }\n"


def _write(root: Path, files: dict) -> Path:
    for name, body in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return root


def test_config_ru_only_uses_rackup(tmp_path):
    plan = _plan(_write(tmp_path, {"config.ru": "run ->(env) { [200, {}, ['ok']] }\n"}), PORT)
    assert plan["framework"] == "ruby_rack"
    assert plan["run"] == f"rackup -o 0.0.0.0 -p {PORT}"
    assert plan["run"].startswith("rackup")
    assert "None" not in plan["run"]


def test_sinatra_app_rb_only(tmp_path):
    plan = _plan(_write(tmp_path, {"app.rb": SINATRA_APP}), PORT)
    assert plan["framework"] == "ruby_rack"
    assert plan["tool"] == "ruby"
    assert plan["run"] == f"ruby -I . app.rb -o 0.0.0.0 -p {PORT}"


def test_config_ru_and_sinatra_prefers_sinatra_file(tmp_path):
    plan = _plan(_write(tmp_path, {"config.ru": "require './app'\nrun Sinatra::Application\n",
                                   "app.rb": SINATRA_APP}), PORT)
    assert plan["run"] == f"ruby -I . app.rb -o 0.0.0.0 -p {PORT}"


def test_gemfile_rails_with_package_json_is_rails(tmp_path):
    # By design: _plan has no Node branch (Node is detected elsewhere), so package.json
    # next to a Rails Gemfile does not divert the Ruby plan.
    plan = _plan(_write(tmp_path, {"Gemfile": "source 'https://rubygems.org'\ngem 'rails', '~> 7.1'\n",
                                   "package.json": '{"name": "assets", "scripts": {"build": "esbuild"}}'}), PORT)
    assert plan["framework"] == "ruby_rails"
    assert plan["run"] == f"bundle exec rails server -b 0.0.0.0 -p {PORT}"


def test_gemfile_jekyll_is_jekyll_not_rails(tmp_path):
    plan = _plan(_write(tmp_path, {"Gemfile": "source 'https://rubygems.org'\ngem 'jekyll', '~> 4.3'\n"}), PORT)
    assert plan["framework"] == "jekyll"
    assert "rails" not in plan["run"]
    assert plan["run"] == f"bundle exec jekyll serve --host 0.0.0.0 --port {PORT}"


def test_gemfile_sinatra_rack_uses_bundle_rackup(tmp_path):
    plan = _plan(_write(tmp_path, {"Gemfile": "source 'https://rubygems.org'\ngem 'sinatra'\ngem 'rack'\n",
                                   "config.ru": "require './app'\nrun Sinatra::Application\n",
                                   "app.rb": SINATRA_APP}), PORT)
    assert plan["framework"] == "ruby_rack"
    assert plan["tool"] == "bundle"
    assert plan["run"] == f"bundle exec rackup -o 0.0.0.0 -p {PORT}"


def test_gemfile_with_bin_rails_is_rails(tmp_path):
    plan = _plan(_write(tmp_path, {"Gemfile": "source 'https://rubygems.org'\ngem 'puma'\n",
                                   "bin/rails": "#!/usr/bin/env ruby\n"}), PORT)
    assert plan["framework"] == "ruby_rails"


@pytest.mark.parametrize("files", [
    {"config.ru": "run App\n"},
    {"app.rb": SINATRA_APP},
    {"server.rb": 'require "sinatra/base"\n'},
    {"config.ru": "run App\n", "app.rb": SINATRA_APP},
    {"Gemfile": "gem 'rack'\n", "config.ru": "run App\n"},
    {"Gemfile": "gem 'rails'\n"},
    {"Gemfile": "gem 'github-pages'\n"},
], ids=["config_ru", "sinatra_app", "sinatra_base_dq", "ru_plus_sinatra", "gemfile_rack", "gemfile_rails", "github_pages"])
def test_no_run_command_contains_none(tmp_path, files):
    plan = _plan(_write(tmp_path, files), PORT)
    assert plan is not None
    assert "None" not in plan["run"]
    assert str(PORT) in plan["run"]


def test_plain_rb_without_sinatra_or_config_ru_has_no_plan(tmp_path):
    plan = _plan(_write(tmp_path, {"script.rb": "puts 'hello'\n"}), PORT)
    assert plan is None
