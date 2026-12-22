"""Fix #207: _php_image composer.json 'php' kisitindan 8.4'un karsilayamadigi alt siniri (^8.5) cozer."""
import json

import pytest

from backend.services import polyglot


def _repo(tmp_path, php=None, raw=None):
    if raw is not None:
        (tmp_path / "composer.json").write_text(raw, encoding="utf-8")
    elif php is not None:
        (tmp_path / "composer.json").write_text(json.dumps({"require": {"php": php}}), encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("php", ["^8.5", ">=8.5", ">= 8.5.0", "~8.5.0", "^8.5.1", "8.5.*", ">=8.5 <9.0", "^8.5 || ^9.0"])
def test_php_85_lower_bound_selects_85(tmp_path, php):
    assert polyglot._php_image(_repo(tmp_path, php)) == "php:8.5-cli"


@pytest.mark.parametrize("php", ["^8.4", ">=8.2", "^8.2 || ^8.5", "~8.4.0", ">=8.1 <8.6", "^8.0", "8.*", "~8.1", "*"])
def test_85_not_forced_when_84_suffices(tmp_path, php):
    assert polyglot._php_image(_repo(tmp_path, php)) == "php:8.4-cli"


@pytest.mark.parametrize("php", ["^9.0", ">=9", "^8.6", ">=8.6"])
def test_unsupported_versions_stay_84(tmp_path, php):
    assert polyglot._php_image(_repo(tmp_path, php)) == "php:8.4-cli"


@pytest.mark.parametrize("php", ["", "garbage", "^8.5 - 9", "!=8.4", "dev-master", "^8.x.y.z.q"])
def test_unparseable_or_ambiguous_stays_84(tmp_path, php):
    assert polyglot._php_image(_repo(tmp_path, php)) == "php:8.4-cli"


def test_no_constraint_missing_file_and_broken_json(tmp_path):
    assert polyglot._php_image(tmp_path) == "php:8.4-cli"
    assert polyglot._php_image(_repo(tmp_path, raw="{not json")) == "php:8.4-cli"
    assert polyglot._php_image(_repo(tmp_path, raw=json.dumps({"require": {"ext-gd": "*"}}))) == "php:8.4-cli"
    assert polyglot._php_image(_repo(tmp_path, raw="[]")) == "php:8.4-cli"


def test_php7_rule_unchanged(tmp_path):
    assert polyglot._php_image(_repo(tmp_path, "^7.4")) == "php:7.4-cli"
    assert polyglot._php_image(_repo(tmp_path, ">=7.2")) == "php:7.4-cli"
    assert polyglot._php_image(_repo(tmp_path, "^7.4 || ^8.0")) == "php:8.4-cli"


def _plan_for(tmp_path, php):
    (tmp_path / "composer.json").write_text(json.dumps({"require": {"php": php, "ext-gmp": "*"}}), encoding="utf-8")
    return polyglot._plan(tmp_path, 8000)


def test_plan_uses_85_image_and_keeps_install_run(tmp_path):
    plan = _plan_for(tmp_path, "^8.5")
    assert plan["image"] == "php:8.5-cli"
    assert "install-php-extensions gmp" in plan["install"] and "composer install" in plan["install"]


def test_plan_identical_to_84_when_unaffected(tmp_path):
    a = tmp_path / "a"; a.mkdir()
    b = tmp_path / "b"; b.mkdir()
    pa, pb = _plan_for(a, "^8.4"), _plan_for(b, "^9.0")
    assert pa["image"] == pb["image"] == "php:8.4-cli"
    assert pa["install"] == pb["install"] and pa["run"] == pb["run"]


def test_plan_without_missing_ext_keeps_composer_image(tmp_path):
    (tmp_path / "composer.json").write_text(json.dumps({"require": {"php": "^8.5"}}), encoding="utf-8")
    assert polyglot._plan(tmp_path, 8000)["image"] == "composer:2"
