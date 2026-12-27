"""Fix #257: composer.json without `type` and without an app entry (artisan, public/index.php ...) is a library (out_of_scope)."""
import json

from backend.services import polyglot
from backend.services.detector import StackDetector


def _w(d, name, text):
    f = d / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")


PLUGIN = {"name": "vendor/filament-plugin", "require": {"php": "^8.2"}, "autoload": {"psr-4": {"V\\": "src/"}}}


def test_filament_plugin_shape_is_library(tmp_path):
    _w(tmp_path, "composer.json", PLUGIN)
    _w(tmp_path, "src/Plugin.php", "<?php\n")
    _w(tmp_path, "tests/Pest.php", "<?php\n")
    assert polyglot._php_library_reason(tmp_path)
    stack = StackDetector().analyze(tmp_path, 8301)
    assert stack.framework == "library" and stack.run_command is None and not stack.services


def test_any_entry_or_project_type_keeps_old_behaviour(tmp_path):
    for entry in ("artisan", "public/index.php", "index.php", "web/index.php", "bin/console"):
        d = tmp_path / entry.replace("/", "_")
        _w(d, "composer.json", PLUGIN)
        _w(d, entry, "<?php\n")
        assert polyglot._php_library_reason(d) is None, entry
        assert StackDetector().analyze(d, 8301).framework != "library", entry
    d = tmp_path / "typed"
    _w(d, "composer.json", {**PLUGIN, "type": "project"})
    assert polyglot._php_library_reason(d) is None and StackDetector().analyze(d, 8301).framework != "library"
    d = tmp_path / "typed_lib"
    _w(d, "composer.json", {**PLUGIN, "type": "library"})
    assert "Fix #548" in polyglot._php_library_reason(d)  # acikca `library` yazan paket de kapsam disidir


def test_invalid_composer_json_is_not_library(tmp_path):
    _w(tmp_path, "composer.json", "{not json")
    assert polyglot._php_library_reason(tmp_path) is None


def test_laravel_app_unchanged(tmp_path):
    _w(tmp_path, "composer.json", {"name": "a/app", "require": {"laravel/framework": "^11"}})
    _w(tmp_path, "artisan", "#!/usr/bin/env php\n")
    assert StackDetector().analyze(tmp_path, 8301).framework != "library"
