"""Fix #210: php:X-cli imajinda composer'dan once git/unzip kurulur (RAWeb, project-real-estate)."""
import json

from backend.services import polyglot


def _w(d, data):
    (d / "composer.json").write_text(json.dumps(data), encoding="utf-8")


def test_php_image_path_installs_git_before_composer(tmp_path):
    _w(tmp_path, {"require": {"php": "^8.2", "ext-intl": "*"}})
    plan = polyglot._plan(tmp_path, 9000)
    ins = plan["install"]
    assert plan["image"].startswith("php:")
    assert ins.startswith("(apt-get update && apt-get install -y --no-install-recommends git unzip")
    assert "|| echo 'UYARI" in ins  # hata uyari yazar, kurulum surer
    assert ins.index("git unzip") < ins.index("install-php-extensions") < ins.index("composer install")
    assert '"' not in polyglot.PHP_GIT_PRELUDE and "$" not in polyglot.PHP_GIT_PRELUDE
    assert "install-php-extensions intl zip @composer && COMPOSER_PROCESS_TIMEOUT=1800 composer install" in ins


def test_composer_image_path_unchanged(tmp_path):
    _w(tmp_path, {"require": {"ext-json": "*", "slim/slim": "^4"}})
    plan = polyglot._plan(tmp_path, 9000)
    assert plan["image"] == "composer:2"
    assert plan["install"] == "COMPOSER_PROCESS_TIMEOUT=1800 composer install --no-interaction"
    assert "apt-get" not in plan["install"]


def test_deterministic(tmp_path):
    _w(tmp_path, {"require": {"ext-gd": "*"}})
    assert polyglot._plan(tmp_path, 9000)["install"] == polyglot._plan(tmp_path, 9000)["install"]
