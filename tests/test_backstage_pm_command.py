"""Fix #87: Backstage çalıştırma komutu paket yöneticisine uygun betik biçiminde üretilir ('npm dev' asla)."""
import json

import pytest

from backend.services.detector import StackDetector
from backend.services.detector_node import _pm_script_cmd

MISSING = "Fix #87: Backstage kök package.json içinde start/dev betiği yok; çalıştırma komutu üretilmedi"


def _repo(tmp_path, scripts, lock="package-lock.json", config=None):
    (tmp_path / "backstage.json").write_text('{"version": "1.30.0"}', encoding="utf-8")
    root = {"name": "root", "private": True, "workspaces": ["packages/*"], "scripts": scripts,
            "devDependencies": {"@backstage/cli": "^0.26.0"}}
    (tmp_path / "package.json").write_text(json.dumps(root), encoding="utf-8")
    if lock:
        (tmp_path / lock).write_text("", encoding="utf-8")
    if config is not None:
        (tmp_path / "app-config.yaml").write_text(config, encoding="utf-8")
    return StackDetector().analyze(tmp_path)


def test_npm_dev_becomes_npm_run_dev(tmp_path):
    info = _repo(tmp_path, {"dev": "backstage-cli repo start"})
    assert info.framework == "backstage"
    assert info.run_command == "npm run dev"
    assert "npm dev" not in info.run_command
    assert info.services[0]["run_command"] == "npm run dev"
    assert info.install_command == "npm install"


def test_yarn_dev_unchanged(tmp_path):
    info = _repo(tmp_path, {"dev": "backstage-cli repo start"}, lock="yarn.lock")
    assert info.run_command == "yarn dev"
    assert info.install_command == "yarn install"


def test_pnpm_dev(tmp_path):
    info = _repo(tmp_path, {"dev": "backstage-cli repo start"}, lock="pnpm-lock.yaml")
    assert info.run_command == "pnpm dev"


def test_npm_start(tmp_path):
    info = _repo(tmp_path, {"start": "backstage-cli repo start"})
    assert info.run_command == "npm start"


def test_start_preferred_over_dev(tmp_path):
    info = _repo(tmp_path, {"dev": "y", "start": "x"})
    assert info.run_command == "npm start"


def test_backstage_cli_script_name_used(tmp_path):
    info = _repo(tmp_path, {"serve": "backstage-cli repo start", "lint": "backstage-cli repo lint"})
    assert info.run_command == "npm run serve"


def test_package_start_script_name_used_with_yarn(tmp_path):
    info = _repo(tmp_path, {"web": "backstage-cli package start"}, lock="yarn.lock")
    assert info.run_command == "yarn web"


def test_no_runnable_script_gives_none_and_note(tmp_path):
    info = _repo(tmp_path, {"lint": "backstage-cli repo lint", "build": "tsc"})
    assert info.framework == "backstage"
    assert info.run_command is None
    assert info.services[0]["run_command"] is None
    assert MISSING in info.detected_files
    assert MISSING in info.services[0]["note"]
    assert info.install_command == "npm install"


def test_fix33_ports_preserved(tmp_path):
    cfg = "app:\n  baseUrl: http://localhost:3001\nbackend:\n  listen:\n    port: 7008\n"
    info = _repo(tmp_path, {"dev": "backstage-cli repo start"}, config=cfg)
    svc = info.services[0]
    assert info.run_command == "npm run dev"
    assert svc["port"] == 3001
    assert svc["extra_ports"] == {"backend": 7008}
    assert "3001/7008" in svc["note"]
    assert "app-config.yaml" in info.detected_files
    assert "--port" not in info.run_command


@pytest.mark.parametrize("pm,script,expected", [
    ("npm", "start", "npm start"), ("yarn", "start", "yarn start"), ("pnpm", "start", "pnpm start"),
    ("bun", "start", "bun run start"), ("npm", "dev", "npm run dev"), ("yarn", "dev", "yarn dev"),
    ("pnpm", "dev", "pnpm dev"), ("bun", "dev", "bun run dev"),
])
def test_pm_script_cmd_helper(pm, script, expected):
    assert _pm_script_cmd(pm, script) == expected
