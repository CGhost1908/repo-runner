"""Fix #241: gemspec + Gemfile 'gemspec' + config/application.rb yok -> Ruby gem kutuphanesi (bin/rails binstub'i yetmez)."""
from backend.services.detector import StackDetector
from backend.services import polyglot


def _w(d, name, text):
    f = d / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")


GEMSPEC = "Gem::Specification.new do |s|\n s.name = 'x'\n s.add_dependency 'sinatra'\nend\n"


def _gem(d, gemfile="source 'https://rubygems.org'\ngemspec\n"):
    _w(d, "Gemfile", gemfile)
    _w(d, "x.gemspec", GEMSPEC)
    _w(d, "lib/x.rb", "module X; end\n")


def test_gem_with_bundler_rails_binstub_is_library(tmp_path):
    # Betterment/webvalve: bin/rails binstub'i var, config/application.rb yok
    _gem(tmp_path)
    _w(tmp_path, "bin/rails", "#!/usr/bin/env ruby\nrequire 'bundler/setup'\n")
    _w(tmp_path, "examples/sinatra/config.ru", "run App\n")
    assert polyglot._ruby_gem_library_reason(tmp_path)
    stack = StackDetector().analyze(tmp_path, 8301)
    assert stack.framework == "library" and stack.run_command is None and not stack.services


def test_rails_engine_gem_with_application_rb_is_not_library(tmp_path):
    _gem(tmp_path)
    _w(tmp_path, "bin/rails", "#!/usr/bin/env ruby\n")
    _w(tmp_path, "config/application.rb", "module Dummy; class Application < Rails::Application; end; end\n")
    assert polyglot._ruby_gem_library_reason(tmp_path) is None


def test_gem_with_rails_in_gemfile_unchanged(tmp_path):
    _gem(tmp_path, "gemspec\ngem 'rails'\n")
    _w(tmp_path, "bin/rails", "#!/usr/bin/env ruby\n")
    assert polyglot._ruby_gem_library_reason(tmp_path) is None


def test_real_rails_app_without_gemspec_unchanged(tmp_path):
    _w(tmp_path, "Gemfile", "source 'https://rubygems.org'\ngem 'rails'\n")
    _w(tmp_path, "bin/rails", "#!/usr/bin/env ruby\n")
    _w(tmp_path, "config/application.rb", "module App; end\n")
    assert polyglot._ruby_gem_library_reason(tmp_path) is None
    stack = StackDetector().analyze(tmp_path, 8301)
    assert stack.framework != "library"


def test_engine_bin_rails_with_app_path_is_not_library(tmp_path):
    # seuros/action_mcp (onceki turda basarili): kokte config/application.rb yok ama bin/rails APP_PATH ile test/dummy'yi calistirir
    _gem(tmp_path, "source 'https://rubygems.org'\ngemspec\ngem 'falcon'\n")
    _w(tmp_path, "bin/rails", "ENGINE_ROOT = File.expand_path('..', __dir__)\nAPP_PATH = File.expand_path('../test/dummy/config/application', __dir__)\nrequire 'rails/engine/commands'\n")
    assert polyglot._ruby_gem_library_reason(tmp_path) is None
    stack = StackDetector().analyze(tmp_path, 8301)
    assert stack.framework != "library" and "rails server" in (stack.run_command or "")
