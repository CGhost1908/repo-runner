"""Fix #684: Laravel'de deponun kendi yazdigi `db:seed`, bu kosunun kurdugu veritabaninda goclerden sonra bir kez kosar."""
import json
import os
import shlex
import shutil
import subprocess

import pytest

from backend.services import command_risk, polyglot

# eusonlito/GPS-Tracker composer.json 97/108/120 (751ecea)
DEPLOY = ["Composer\\Config::disableProcessTimeout", "@php artisan migrate --force --ansi",
          "@php artisan db:seed --force --ansi --class=\"Database\\Seeders\\Database\"", "@php artisan queue:restart --ansi"]
COMPOSE = "services:\n  mysql:\n    image: 'mysql:8.0'\n    ports: ['3306:3306']\n"
ENV = "APP_KEY=base64:x\nDB_CONNECTION=mysql\nDB_HOST=127.0.0.1\nDB_USERNAME=\n"


def _repo(root, scripts=None, env=ENV, compose=COMPOSE, readme=None):
    (root / "composer.json").write_text(json.dumps({"require": {"php": "^8.2"}, "scripts": scripts or {}}), encoding="utf-8")
    (root / "artisan").write_text("<?php\n", encoding="utf-8")
    (root / ".env.example").write_text(env, encoding="utf-8")
    if compose:
        (root / "docker-compose.yml").write_text(compose, encoding="utf-8")
    if readme:
        (root / "README.md").write_text(readme, encoding="utf-8")
    return polyglot._plan(root, 3000)["run"]


def test_composer_seed_runs_after_migrate_before_serve(tmp_path):
    run = _repo(tmp_path, {"deploy": DEPLOY, "deploy-dev": ["@php artisan db:seed --class=Other"]})
    seed = r"php artisan db:seed --force --ansi --class='Database\Seeders\Database'"
    assert run.count("db:seed --") == 1 and seed in run
    assert run.index("artisan migrate --force") < run.index(seed) < run.index("artisan serve")
    assert not command_risk.gate([run], False)


def test_readme_seed_gets_force(tmp_path):
    # RetroAchievements/RAWeb README
    run = _repo(tmp_path, env=ENV.replace("127.0.0.1", "mysql"), readme="```shell\nsail artisan db:seed\n```\n")
    assert "php artisan db:seed --force" in run


@pytest.mark.parametrize("kw", [
    {"scripts": {"deploy": ["@php artisan migrate --force"]}},                                    # tohum komutu yazmiyor
    {"scripts": {"deploy": DEPLOY}, "compose": None},                                             # veritabani bizim degil
    {"scripts": {"deploy": DEPLOY}, "compose": "services:\n  redis:\n    image: redis:7\n"},     # yalniz redis bizim
    {"scripts": {"deploy": DEPLOY}, "env": ENV.replace("127.0.0.1", "db.example.com")},           # uzak
    {"scripts": {"deploy": DEPLOY}, "env": ENV + "DB_URL=mysql://u:p@db.example.com/x\n"},
    {"scripts": {"test": ["@php artisan db:seed"]}},                                              # test betigi
    {"scripts": {"x": ["@php artisan db:seed --database=prod"]}},                                 # baska baglanti
    {"scripts": {"x": ["@php artisan db:seed --class=A;curl"]}},
    {"readme": "Run `php artisan db:seed` to fill, or php artisan db:seed UserSeeder\n", "compose": None},
])
def test_no_seed_without_every_condition(tmp_path, kw):
    assert "db:seed" not in _repo(tmp_path, **kw)


def _sh():
    git = shutil.which("git")
    found = [os.path.join(os.path.dirname(os.path.dirname(git)), "bin", "sh.exe")] if git and os.name == "nt" else []
    return next((p for p in found if os.path.exists(p)), None) or shutil.which("sh")


@pytest.mark.skipif(not _sh(), reason="sh yok")
@pytest.mark.parametrize("env,dotenv,exit_code,expected", [
    ({}, "DB_HOST=127.0.0.1\r\n", 0, "SEED"),
    ({"DB_HOST": "mysql"}, "DB_HOST=uzak.example.com\n", 0, "SEED"),
    ({}, 'DB_HOST="mysql"\n', 0, "SEED"),
    ({"DB_HOST": "uzak.example.com"}, "DB_HOST=127.0.0.1\n", 0, "atlandi"),     # kullanici sonradan uzak adres verdi
    ({}, "DB_HOST=uzak.example.com\n", 0, "atlandi"),
    ({"DATABASE_URL": "mysql://u:p@uzak/x"}, "DB_HOST=127.0.0.1\n", 0, "atlandi"),
    ({}, "DB_HOST=127.0.0.1\n", 1, "UYARI: db:seed basarisiz"),
])
def test_step_checks_the_real_target_at_run_time(tmp_path, env, dotenv, exit_code, expected):
    _repo(tmp_path, {"deploy": DEPLOY})
    step = polyglot._laravel_prepare(tmp_path)[-1]
    (tmp_path / ".env").write_bytes(dotenv.encode())
    script = f"php() {{ echo SEED; return {exit_code}; }}; {step} && echo SERVE; sleep 1"   # Fix #744: tohum arkada, cikti sirasi sabit degil
    wrapped = shlex.split('sh -c "' + script.replace('"', "'") + '"')[2]        # polyglot'un sarmalamasi
    clean = {k: v for k, v in os.environ.items() if k not in ("DB_HOST", "DB_URL", "DATABASE_URL")}
    out = subprocess.run([_sh(), "-c", wrapped], cwd=tmp_path, env={**clean, **env}, capture_output=True, text=True,
                         stdin=subprocess.DEVNULL, timeout=20).stdout
    assert expected in out and "SERVE" in out and ("SEED" in out) == (expected != "atlandi")
