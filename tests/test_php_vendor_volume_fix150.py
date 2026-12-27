"""Fix #150: PHP'de `composer install` vendor klasoru anonim Docker birimine tasinir (agsiz, Docker'siz)."""
import json
import shlex
import subprocess
from types import SimpleNamespace

import pytest

from backend.services import command_risk, polyglot, sidecars
from backend.services import process_runner as pr_module
from backend.services.process_runner import ProcessRunner
from tools.trials import loop


def _cj(d, data):
    (d / "composer.json").write_text(json.dumps(data), encoding="utf-8")


def _cmd(d, plan):
    return polyglot._containerize(d, 9000, plan["image"], plan["install"], plan["run"],
                                  volumes=tuple(plan.get("volumes") or ()))


def test_default_vendor_volume(tmp_path):
    _cj(tmp_path, {"require": {"slim/slim": "^4"}})
    assert polyglot._php_vendor_volumes(tmp_path) == ("/app/vendor",)
    plan = polyglot._plan(tmp_path, 9000)
    assert plan["volumes"] == ("/app/vendor",)
    mount = tmp_path.resolve().as_posix()
    assert f'-v "{mount}:/app" -v /app/vendor -w /app composer:2 sh -c' in _cmd(tmp_path, plan)


def test_custom_vendor_dir_is_normalized(tmp_path):
    _cj(tmp_path, {"config": {"vendor-dir": "./libs/vend/"}})
    assert polyglot._php_vendor_volumes(tmp_path) == ("/app/libs/vend",)
    _cj(tmp_path, {"config": {"vendor-dir": "lib/php_v-1.x"}})
    assert polyglot._php_vendor_volumes(tmp_path) == ("/app/lib/php_v-1.x",)


@pytest.mark.parametrize("bad", ["/abs/vendor", "../vendor", "a/../b", "my vendor", "$HOME/v", "a;b", ".", "./", "",
                                 "C:/v", "a`b", "..", "...", "a\nb", 5, None, ["vendor"]])
def test_unsafe_vendor_dir_adds_no_volume(tmp_path, bad):
    _cj(tmp_path, {"config": {"vendor-dir": bad}})
    assert polyglot._php_vendor_volumes(tmp_path) == ()  # varsayilan vendor'a da dusulmez
    assert "volumes" in polyglot._plan(tmp_path, 9000)
    assert polyglot._plan(tmp_path, 9000)["volumes"] == ()


def test_filled_vendor_is_not_hidden(tmp_path):
    _cj(tmp_path, {"require": {}})
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor" / "autoload.php").write_text("<?php", encoding="utf-8")
    assert polyglot._php_vendor_volumes(tmp_path) == ()
    _cj(tmp_path, {"config": {"vendor-dir": "libs"}})
    (tmp_path / "libs").mkdir()
    (tmp_path / "libs" / "x.php").write_text("<?php", encoding="utf-8")
    assert polyglot._php_vendor_volumes(tmp_path) == ()


def test_empty_vendor_still_gets_volume(tmp_path):
    _cj(tmp_path, {"require": {}})
    (tmp_path / "vendor").mkdir()
    assert polyglot._php_vendor_volumes(tmp_path) == ("/app/vendor",)


def test_vendor_path_that_is_a_file_adds_no_volume(tmp_path):
    _cj(tmp_path, {"require": {}})
    (tmp_path / "vendor").write_text("x", encoding="utf-8")
    assert polyglot._php_vendor_volumes(tmp_path) == ()


def test_no_composer_json_command_is_unchanged(tmp_path):
    (tmp_path / "index.php").write_text("<?php echo 1;", encoding="utf-8")
    plan = polyglot._plan(tmp_path, 9000)
    assert plan["install"] is None and plan["volumes"] == ()
    mount = tmp_path.resolve().as_posix()
    assert _cmd(tmp_path, plan).count(" -v ") == 1
    assert f'-v "{mount}:/app" -w /app composer:2 sh -c' in _cmd(tmp_path, plan)


@pytest.mark.parametrize("text", ["{", "[1, 2]", '"x"', "", "null"])
def test_broken_composer_json_does_not_raise(tmp_path, text):
    (tmp_path / "composer.json").write_text(text, encoding="utf-8")
    assert polyglot._php_vendor_volumes(tmp_path) == ()
    polyglot._plan(tmp_path, 9000)  # istisna firlatmamali


def test_non_dict_config_falls_back_to_default(tmp_path):
    _cj(tmp_path, {"config": ["x"]})
    assert polyglot._php_vendor_volumes(tmp_path) == ("/app/vendor",)
    _cj(tmp_path, {"config": {"sort-packages": True}})
    assert polyglot._php_vendor_volumes(tmp_path) == ("/app/vendor",)


def test_extension_path_fix146_also_carries_volume(tmp_path):
    _cj(tmp_path, {"require": {"php": "^8.2", "ext-intl": "*"}})
    plan = polyglot._plan(tmp_path, 9000)
    assert plan["image"] == "php:8.4-cli"
    assert plan["volumes"] == ("/app/vendor",)
    assert "install-php-extensions intl zip @composer && COMPOSER_PROCESS_TIMEOUT=1800 composer install" in plan["install"]
    assert ' -v /app/vendor -w /app php:8.4-cli sh -c' in _cmd(tmp_path, plan)


def test_timeouts_and_fix147_unchanged(tmp_path):
    _cj(tmp_path, {"require": {}})
    plan = polyglot._plan(tmp_path, 9000)
    assert plan["install"] == "COMPOSER_PROCESS_TIMEOUT=1800 composer install --no-interaction"


def test_containerize_without_volumes_matches_old_output(tmp_path):
    cmd = polyglot._containerize(tmp_path, 9000, "node:20", "npm ci", "npm start 9000", app_port=9000)
    mount = tmp_path.resolve().as_posix()
    name = polyglot.re.sub(r"[^a-z0-9]", "", tmp_path.name.lower())[:30]
    assert cmd == (f'docker run --rm --name rr_{name}_9000 -p 9000:9000 -e PORT=9000 '
                   f'-v "{mount}:/app" -w /app node:20 sh -c "npm ci && npm start 9000"')


def test_join_pod_keeps_both_volumes_and_risk_gate_passes(tmp_path):
    _cj(tmp_path, {"require": {}})
    plan = polyglot._plan(tmp_path, 9000)
    text = _cmd(tmp_path, plan)
    cmd = shlex.split(text)  # routes.py ayni ayristirmayi kullanir
    assert cmd.count("-v") == 2 and "/app/vendor" in cmd
    out = sidecars.join_pod(cmd, tmp_path, [])
    assert out.count("-v") == 2
    assert out[out.index("/app/vendor") - 1] == "-v"
    assert "-p" not in out and "--network" in out
    assert command_risk.assess([text]) == []
    assert not [r for r in command_risk.assess([text]) if r["rule"] == "docker_privileged"]


def _record(monkeypatch, calls):
    monkeypatch.setattr(
        pr_module.subprocess, "run",
        lambda cmd, *a, **k: calls.append(list(cmd)) or subprocess.CompletedProcess(cmd, 0, "", ""),
    )


def test_remove_container_rr_prefix_uses_v_flag(monkeypatch):
    calls: list[list[str]] = []
    _record(monkeypatch, calls)
    ProcessRunner()._remove_container("rr_app_9000")
    ProcessRunner()._remove_container("app-1")
    ProcessRunner()._remove_container("xrr_app")
    assert calls == [["docker", "rm", "-f", "-v", "rr_app_9000"],
                     ["docker", "rm", "-f", "app-1"],
                     ["docker", "rm", "-f", "xrr_app"]]


def test_remove_trial_containers_filters_rr_prefix_and_removes_volumes(monkeypatch):
    calls: list[list[str]] = []

    def fake_run(cmd, *a, **k):
        calls.append(list(cmd))
        return SimpleNamespace(stdout="abc123 def456\n" if cmd[1] == "ps" else "", returncode=0)

    monkeypatch.setattr(loop.shutil, "which", lambda n: "docker")
    monkeypatch.setattr(loop.subprocess, "run", fake_run)
    loop.remove_trial_containers()
    assert calls[0] == ["docker", "ps", "-aq", "--filter", "name=^rr_"]
    assert calls[1] == ["docker", "rm", "-f", "-v", "abc123", "def456"]
