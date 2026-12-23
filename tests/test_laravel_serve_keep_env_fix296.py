"""Fix #296: `artisan serve` drops container env vars; --no-reload (when supported) keeps LOG_CHANNEL=stderr etc."""
from backend.services import polyglot

SERVE = "php artisan serve --host=0.0.0.0 --port=3000"


def test_serve_gets_guarded_no_reload():
    out = polyglot.laravel_serve_keep_env(f"composer install && {SERVE}")
    assert out.startswith("composer install && (if php artisan serve --help 2>/dev/null | grep -q -e --no-reload; then ")
    assert f"then {SERVE} --no-reload; else {SERVE}; fi)" in out
    assert "$" not in out and '"' not in out  # survives the outer sh -c "..." wrapper


def test_non_serve_commands_are_untouched():
    for run in ("php -S 0.0.0.0:3000 -t public", "npm start", f"{SERVE} --env=local"):
        assert polyglot.laravel_serve_keep_env(run) == run


def _laravel(root):
    (root / "composer.json").write_text('{"require":{"laravel/framework":"^11.0"}}', encoding="utf-8")
    (root / "artisan").write_text("<?php\n", encoding="utf-8")
    (root / ".env.example").write_text("APP_KEY=base64:x\nLOG_CHANNEL=stack\n", encoding="utf-8")


def test_plan_run_is_unchanged_but_docker_command_carries_no_reload(tmp_path, monkeypatch):
    _laravel(tmp_path)
    assert polyglot._plan(tmp_path, 3000)["run"] == SERVE  # host (non-docker) command stays byte-identical
    monkeypatch.setattr(polyglot.shutil, "which", lambda name: "docker" if name == "docker" else None)
    info = polyglot.analyze_polyglot(tmp_path, 3000, [], [])
    assert "--no-reload" in info.run_command and "LOG_CHANNEL=stderr" in info.run_command
