"""Fix #548: `type: library` Composer paketi kapsam disi; `composer serve` = testbench ise workbench calisir."""
import json

from backend.services import command_risk
from backend.services.detector import StackDetector

PACKAGE = {"name": "a/b", "type": "library", "require": {"php": "^8.2"}, "autoload": {"psr-4": {"A\\": "src/"}}}
SERVE = ["Composer\\Config::disableProcessTimeout", "@build", "@php vendor/bin/testbench serve --ansi"]
BENCH = {**PACKAGE, "scripts": {"serve": SERVE, "build": "@php vendor/bin/testbench workbench:build --ansi"}}


def _analyze(tmp_path, monkeypatch, composer, files=None):
    monkeypatch.setattr("shutil.which", lambda name, *a, **k: name if name.startswith("docker") else None)
    for rel, text in {"composer.json": json.dumps(composer), "src/A.php": "<?php\n", **(files or {})}.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8301)


def test_declared_library_is_out_of_scope(tmp_path, monkeypatch):  # laravel-idempotency, telegram-bot-sdk
    info = _analyze(tmp_path, monkeypatch, PACKAGE)
    assert info.framework == "library" and info.run_command is None


def test_library_with_a_page_still_runs(tmp_path, monkeypatch):
    assert _analyze(tmp_path, monkeypatch, PACKAGE, {"demo/index.php": "<?php\n"}).run_command


def test_testbench_workbench_is_served(tmp_path, monkeypatch):  # capell, waterline
    info = _analyze(tmp_path, monkeypatch, BENCH, {
        "testbench.yaml": "laravel: '@testbench'\nenv:\n  APP_URL: 'http://localhost:8000'\n", "public/app.css": ""})
    run = info.run_command
    assert "composer run --no-interaction build && APP_URL=http://localhost:8301 php vendor/bin/testbench serve" in run
    assert "--host=0.0.0.0 --port=8301" in run and "ASSET_URL" not in run and "php -S" not in run
    assert command_risk.gate([info.install_command, run], None) is None


def test_testbench_only_for_tests_is_a_library(tmp_path, monkeypatch):
    composer = {**PACKAGE, "scripts": {"test": "vendor/bin/testbench package:test"}}
    assert _analyze(tmp_path, monkeypatch, composer, {"testbench.yaml": "providers: []\n"}).framework == "library"
