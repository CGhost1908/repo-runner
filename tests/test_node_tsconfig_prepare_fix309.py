"""Fix #309: root tsconfig extends a not-yet-generated `.nuxt/tsconfig.json` -> the root prepare script runs before dev."""
import json
from pathlib import Path

import pytest

from backend.services.detector import StackDetector
from backend.services.node_selfimport import tsconfig_prepare_script

TS = '{ "extends": ["./.nuxt/tsconfig.json", "@x/code-standards/tsconfig/strict.json"], "exclude": ["playground"] }'
SCRIPTS = {"dev": "nuxi dev playground", "dev:prepare": "nuxt-module-build build --stub && nuxi prepare playground"}


def _repo(tmp_path: Path, scripts=SCRIPTS, tsconfig=TS):
    (tmp_path / "package.json").write_text(json.dumps(
        {"name": "my-module", "devDependencies": {"nuxt": "^3"}, "scripts": scripts}), encoding="utf-8")
    (tmp_path / "pnpm-lock.yaml").write_text("lockfileVersion: 9\n", encoding="utf-8")
    if tsconfig is not None:
        (tmp_path / "tsconfig.json").write_text(tsconfig, encoding="utf-8")
    (tmp_path / "playground").mkdir(exist_ok=True)
    (tmp_path / "playground" / "nuxt.config.ts").write_text("export default { modules: ['../src/module'] }", encoding="utf-8")


def test_dev_prepare_runs_before_dev(tmp_path):
    _repo(tmp_path)
    assert tsconfig_prepare_script(tmp_path) == "dev:prepare"
    run = StackDetector().analyze(tmp_path, port=8301).run_command
    assert run.startswith("(pnpm run dev:prepare || echo WARNING: dev:prepare failed) && ")
    assert run.endswith("pnpm run dev --port 8301") or "pnpm run dev" in run.split("&&", 1)[1]


def test_prepare_candidate_only_with_nuxt_prepare_body(tmp_path):
    _repo(tmp_path, {"dev": "nuxi dev playground", "prepare": "nuxt-module-build prepare && nuxi prepare playground"})
    assert tsconfig_prepare_script(tmp_path) == "prepare"
    _repo(tmp_path, {"dev": "nuxi dev playground", "prepare": "husky install"})
    assert tsconfig_prepare_script(tmp_path) is None


def test_generated_file_already_present_means_no_change(tmp_path):
    _repo(tmp_path)
    (tmp_path / ".nuxt").mkdir()
    (tmp_path / ".nuxt" / "tsconfig.json").write_text("{}", encoding="utf-8")
    assert tsconfig_prepare_script(tmp_path) is None


@pytest.mark.parametrize("tsconfig", [None, '{"extends": "./tsconfig.base.json"}', "not json", '{"extends": "@nuxt/tsconfig"}'])
def test_other_tsconfigs_unchanged(tmp_path, tsconfig):
    _repo(tmp_path, tsconfig=tsconfig)
    assert tsconfig_prepare_script(tmp_path) is None
    assert "dev:prepare" not in (StackDetector().analyze(tmp_path, port=8301).run_command or "")
