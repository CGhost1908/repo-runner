"""Fix #615: composer betiginin onbellege aldigi ayar, sonradan uretilen APP_KEY'i gizlemez (agsiz)."""
from backend.services import polyglot


def test_config_cache_is_cleared_right_after_the_key_is_written(tmp_path):
    # eusonlito/GPS-Tracker: bootstrap/cache/config.php 04:38:34 `'key' => ''`, .env APP_KEY 04:39:35 -> MissingAppKeyException
    (tmp_path / "artisan").write_text("", encoding="utf-8")
    (tmp_path / ".env.example").write_text("APP_KEY=\n", encoding="utf-8")
    steps = polyglot._laravel_prepare(tmp_path)
    key = next(i for i, s in enumerate(steps) if "key:generate" in s)
    assert steps[key + 1].startswith("(php artisan config:clear") and "||" in steps[key + 1]


def test_filled_key_adds_no_step(tmp_path):
    (tmp_path / "artisan").write_text("", encoding="utf-8")
    (tmp_path / ".env.example").write_text("APP_KEY=base64:x\n", encoding="utf-8")
    assert not any("config:clear" in s for s in polyglot._laravel_prepare(tmp_path))
