"""Fix #616: Laravel'in ETKIN Redis istemcisi phpredis ise eklenti kapsayiciya kurulur (agsiz)."""
import pytest

from backend.services import polyglot

# RetroAchievements/RAWeb config/database.php:101, docker-compose.yml:18, .env.example:59,69
SAIL = "'client' => env('APP_ENV') === 'local' && env('LARAVEL_SAIL') ? 'phpredis' : env('REDIS_CLIENT', 'phpredis'),"
PLAIN = "'client' => env('REDIS_CLIENT', 'phpredis'),"
PREDIS = "'client' => env('REDIS_CLIENT', 'predis'),"
ENV = "APP_ENV=local\nAPP_KEY=x\nDB_CONNECTION=mysql\nREDIS_HOST=127.0.0.1\nREDIS_CLIENT=predis\nQUEUE_CONNECTION=redis\n"


def _repo(root, client, env=ENV, sail=True):
    (root / "config").mkdir()
    (root / "config" / "database.php").write_text(f"<?php return ['redis' => [\n  {client}\n]];", encoding="utf-8")
    (root / "artisan").write_text("", encoding="utf-8")
    (root / ".env.example").write_text(env, encoding="utf-8")
    (root / "composer.json").write_text('{"require": {"ext-gmp": "*", "predis/predis": "^3.8"}}', encoding="utf-8")
    if sail:
        (root / "docker-compose.yml").write_text(
            "services:\n  laravel.test:\n    build: ./docker\n    ports: ['80:80']\n    environment:\n      LARAVEL_SAIL: 1\n",
            encoding="utf-8")
    return root


def test_sail_condition_from_compose_selects_phpredis_over_env(tmp_path):
    assert "redis" in polyglot._php_missing_exts(_repo(tmp_path, SAIL))


@pytest.mark.parametrize("client,env,expected", [
    (SAIL, ENV, False),                                       # sail degil: .env `predis` gecerli
    (PLAIN, ENV, False),
    (PLAIN, ENV.replace("REDIS_CLIENT=predis\n", ""), True),   # Laravel varsayilani phpredis
    (PREDIS, ENV.replace("REDIS_CLIENT=predis\n", ""), False),
    (PLAIN, ENV.replace("REDIS_CLIENT=predis\n", "").replace("QUEUE_CONNECTION=redis", "QUEUE_CONNECTION=sync"), False),
])
def test_only_the_effective_client_counts(tmp_path, client, env, expected):
    assert ("redis" in polyglot._php_missing_exts(_repo(tmp_path, client, env, sail=False))) is expected
