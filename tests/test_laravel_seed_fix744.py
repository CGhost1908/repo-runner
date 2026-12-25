"""Fix #744: uzun suren `db:seed` sunucunun (`artisan serve`) acilmasini engellemez; hizli tohum ve tohumsuz biçim aynı kalır.

RetroAchievements/RAWeb (325707c): `PlayerAchievementsSeeder` 983 sn'ye kadar suruyordu, sunucu hic baslamadi.
"""
import json
import os
import shlex
import shutil
import subprocess

import pytest

from backend.services import command_risk, polyglot

COMPOSE = "services:\n  mysql:\n    image: 'mysql:8.0'\n    ports: ['3306:3306']\n"
ENV = "APP_KEY=base64:x\nDB_CONNECTION=mysql\nDB_HOST=mysql\n"


def _repo(root, readme="```shell\nsail artisan db:seed\n```\n"):
    (root / "composer.json").write_text(json.dumps({"require": {"php": "^8.2"}}), encoding="utf-8")
    (root / "artisan").write_text("<?php\n", encoding="utf-8")
    (root / ".env.example").write_text(ENV, encoding="utf-8")
    (root / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
    if readme:
        (root / "README.md").write_text(readme, encoding="utf-8")
    return polyglot._plan(root, 3000)["run"]


def _sh():
    git = shutil.which("git")
    found = [os.path.join(os.path.dirname(os.path.dirname(git)), "bin", "sh.exe")] if git and os.name == "nt" else []
    return next((p for p in found if os.path.exists(p)), None) or shutil.which("sh")


def test_seed_step_is_backgrounded_before_serve(tmp_path):
    run = _repo(tmp_path)
    assert "php artisan db:seed --force" in run and " esac &)" in run
    assert run.index("artisan migrate --force") < run.index("db:seed") < run.index("artisan serve")
    assert not command_risk.gate([run], False)


def test_no_seed_command_leaves_plan_without_seed(tmp_path):
    # basarili Laravel bicimi (OpenDominion tarzi): tohum komutu yok -> plan ayni, arka plan eki yok
    run = _repo(tmp_path, readme=None)
    assert "db:seed" not in run and "esac &" not in run and "artisan migrate --force" in run


@pytest.mark.skipif(not _sh(), reason="sh yok")
def test_slow_seed_does_not_delay_serve(tmp_path):
    _repo(tmp_path)
    step = polyglot._laravel_prepare(tmp_path)[-1]
    (tmp_path / ".env").write_bytes(b"DB_HOST=mysql\n")
    script = f"php() {{ sleep 3; echo SEED; }}; {step} && echo SERVE"
    wrapped = shlex.split('sh -c "' + script.replace('"', "'") + '"')[2]
    out = subprocess.run([_sh(), "-c", wrapped], cwd=tmp_path, capture_output=True, text=True,
                         stdin=subprocess.DEVNULL, timeout=30).stdout
    assert out.split() == ["SERVE", "SEED"]      # sunucu ilk, tohum arkadan biter (arka plan; eski bicimde SEED once gelirdi)
