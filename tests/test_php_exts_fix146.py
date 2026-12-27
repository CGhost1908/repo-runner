"""Fix #146: composer.json/lock'un istedigi PHP eklentileri resmi php imajinda kurulur."""
import json

from backend.services import polyglot


def _w(d, name, data):
    (d / name).write_text(json.dumps(data), encoding="utf-8")


def test_extensions_from_json_and_lock(tmp_path):
    # serveroshq/panel, capell-app/capell
    _w(tmp_path, "composer.json", {"require": {"php": "^8.2", "ext-intl": "*", "ext-json": "*"},
                                   "require-dev": {"ext-pcntl": "*"}})
    _w(tmp_path, "composer.lock", {"packages": [{"name": "a/b", "require": {"ext-bcmath": "*", "php": ">=8"}}],
                                   "packages-dev": [{"name": "c/d", "require": {"ext-mbstring": "*"}}]})
    assert polyglot._php_missing_exts(tmp_path) == ["bcmath", "intl", "pcntl", "zip"]
    plan = polyglot._plan(tmp_path, 9000)
    assert plan["image"] == "php:8.4-cli"
    assert "releases/download/2.13.4/install-php-extensions" in plan["install"]
    assert "install-php-extensions bcmath intl pcntl zip @composer && COMPOSER_PROCESS_TIMEOUT=1800 composer install" \
        in plan["install"]


def test_builtin_only_keeps_composer_image(tmp_path):
    _w(tmp_path, "composer.json", {"require": {"ext-json": "*", "ext-mbstring": "*", "slim/slim": "^4"}})
    plan = polyglot._plan(tmp_path, 9000)
    assert plan["image"] == "composer:2"
    assert plan["install"] == "COMPOSER_PROCESS_TIMEOUT=1800 composer install --no-interaction"  # Fix #147


def test_php7_constraint_selects_74(tmp_path):
    _w(tmp_path, "composer.json", {"require": {"php": "^7.3", "ext-gd": "*"}})
    assert polyglot._php_image(tmp_path) == "php:7.4-cli"
    _w(tmp_path, "composer.json", {"require": {"php": "^7.4|^8.0", "ext-gd": "*"}})
    assert polyglot._php_image(tmp_path) == "php:8.4-cli"
