"""Fix #274: Laravel containers log to stderr so an HTTP 500 stack trace is visible (statamic/statamic, reviactyl/panel)."""
from backend.services import polyglot


def _laravel(root, env_example, logging_php=None):
    (root / "composer.json").write_text('{"require":{"php":"^8.2","laravel/framework":"^11"}}', encoding="utf-8")
    (root / "artisan").write_text("<?php\n", encoding="utf-8")
    (root / ".env.example").write_text(env_example, encoding="utf-8")
    if logging_php is not None:
        (root / "config").mkdir()
        (root / "config" / "logging.php").write_text(logging_php, encoding="utf-8")


def _cmd(root, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda n: "docker" if n == "docker" else None)
    info = polyglot.analyze_polyglot(root, 8301, [], [])
    return info.services[0]["run_command"]


def test_undefined_and_file_channels_get_stderr(tmp_path):
    for body in ("APP_KEY=base64:x\n", "LOG_CHANNEL=stack\n", "LOG_CHANNEL=daily\n", "LOG_CHANNEL=single # x\n",
                 "LOG_CHANNEL=\n"):
        d = tmp_path / str(abs(hash(body)))
        d.mkdir()
        _laravel(d, body)
        assert polyglot.laravel_log_env(d) == ("LOG_CHANNEL=stderr",), body


def test_other_channels_and_custom_logging_without_stderr_are_untouched(tmp_path):
    _laravel(tmp_path, "LOG_CHANNEL=stderr\n")
    assert polyglot.laravel_log_env(tmp_path) == ()
    for body in ("LOG_CHANNEL=slack\n", "LOG_CHANNEL=errorlog\n", "LOG_CHANNEL=null\n"):
        _laravel(tmp_path, body)
        assert polyglot.laravel_log_env(tmp_path) == (), body
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config" / "logging.php").write_text("<?php return ['channels' => ['single' => []]];", encoding="utf-8")
    _laravel(tmp_path, "LOG_CHANNEL=stack\n")
    assert polyglot.laravel_log_env(tmp_path) == ()


def test_container_command_carries_the_env_and_keeps_app_debug(tmp_path, monkeypatch):
    _laravel(tmp_path, "APP_DEBUG=false\nLOG_CHANNEL=daily\n", "<?php return ['channels' => ['stderr' => []]];")
    cmd = _cmd(tmp_path, monkeypatch)
    assert "-e LOG_CHANNEL=stderr " in cmd and "APP_DEBUG" not in cmd


def test_non_laravel_php_is_unchanged(tmp_path, monkeypatch):
    (tmp_path / "index.php").write_text("<?php echo 1;", encoding="utf-8")
    assert "LOG_CHANNEL" not in _cmd(tmp_path, monkeypatch)
