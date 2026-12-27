"""Fix #297: an empty APP_KEY is always generated (no runtime grep guard); a filled key adds no step."""
from backend.services import polyglot


def _laravel(root, env_example, dotenv=None):
    (root / "composer.json").write_text('{"require":{"laravel/framework":"^11.0"}}', encoding="utf-8")
    (root / "artisan").write_text("<?php\n", encoding="utf-8")
    (root / ".env.example").write_text(env_example, encoding="utf-8")
    if dotenv is not None:
        (root / ".env").write_text(dotenv, encoding="utf-8")


def test_empty_key_runs_generate_unconditionally(tmp_path):
    _laravel(tmp_path, "APP_NAME=Statamic\nAPP_KEY=\nDB_CONNECTION=sqlite\n")  # statamic/statamic, reviactyl/panel
    steps = polyglot._laravel_prepare(tmp_path)
    key_step = next(s for s in steps if "key:generate" in s)
    assert "grep" not in key_step and "key:generate --force" in key_step
    assert steps.index(key_step) < next(i for i, s in enumerate(steps) if "migrate" in s)  # key before migrate (panel 2020_04_10 migration)


def test_filled_key_in_env_or_template_adds_no_key_step(tmp_path):
    _laravel(tmp_path, "APP_KEY=\n", dotenv="APP_KEY=base64:abc\n")
    assert not any("key:generate" in s for s in polyglot._laravel_prepare(tmp_path))
    (tmp_path / ".env").unlink()
    (tmp_path / ".env.example").write_text("APP_KEY=base64:x\n", encoding="utf-8")
    assert polyglot._laravel_prepare(tmp_path) == []
