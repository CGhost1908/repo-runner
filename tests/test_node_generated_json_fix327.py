"""Fix #327: config imports a gitignored, not-yet-generated JSON file -> the script that writes it runs before dev."""
import json
from pathlib import Path

import pytest

from backend.services.detector import StackDetector
from backend.services.node_generated_json import generated_json_script

SCRIPTS = {
    "dev": "nuxt dev",
    "build:register": "node cli/build-register.js",
    "build:plugin-data": "node cli/build-plugin-data.js",
    "build:nuxt": "nuxt build",
}
CONFIG = "import register from './fixtures/register.json';\nexport default { modules: [] };\n"


def _repo(tmp_path: Path, scripts=SCRIPTS, config=CONFIG, ignore="fixtures/register.json\n", generated=False):
    (tmp_path / "package.json").write_text(json.dumps(
        {"name": "site", "dependencies": {"nuxt": "^2"}, "scripts": scripts}), encoding="utf-8")
    (tmp_path / "package-lock.json").write_text("{}", encoding="utf-8")
    (tmp_path / "nuxt.config.js").write_text(config, encoding="utf-8")
    (tmp_path / "fixtures").mkdir(exist_ok=True)
    (tmp_path / "fixtures" / "manufacturers.json").write_text("{}", encoding="utf-8")
    (tmp_path / "cli").mkdir(exist_ok=True)
    (tmp_path / "cli" / "build-register.js").write_text("// writes fixtures/register.json", encoding="utf-8")
    (tmp_path / "cli" / "build-plugin-data.js").write_text("// writes plugins", encoding="utf-8")
    if ignore is not None:
        (tmp_path / ".gitignore").write_text(ignore, encoding="utf-8")
    if generated:
        (tmp_path / "fixtures" / "register.json").write_text("{}", encoding="utf-8")


def test_generator_runs_before_dev(tmp_path):
    _repo(tmp_path)
    assert generated_json_script(tmp_path) == "build:register"
    run = StackDetector().analyze(tmp_path, port=8301).run_command
    assert run.startswith("(npm run build:register || echo WARNING: generator script build:register failed) && ")
    assert "nuxt" in run.split("&&", 1)[1] or "npm run dev" in run.split("&&", 1)[1]


def test_existing_generated_file_means_no_change(tmp_path):
    _repo(tmp_path, generated=True)
    assert generated_json_script(tmp_path) is None
    assert "build:register" not in (StackDetector().analyze(tmp_path, port=8301).run_command or "")


@pytest.mark.parametrize("ignore", [None, "node_modules\n", "fixtures/register.json\n!fixtures/register.json\n"])
def test_not_gitignored_or_negated_is_unchanged(tmp_path, ignore):
    _repo(tmp_path, ignore=ignore)
    assert generated_json_script(tmp_path) is None
    assert "build:register" not in (StackDetector().analyze(tmp_path, port=8301).run_command or "")


@pytest.mark.parametrize("scripts", [
    {"dev": "nuxt dev", "build:register": "node cli/build-register.js && node cli/other.js"},   # chain
    {"dev": "nuxt dev", "build:register": "node cli/missing.js"},                               # script file absent
    {"dev": "nuxt dev", "build:other": "node cli/build-plugin-data.js"},                        # name lacks the file stem
    {"dev": "nuxt dev", "register": "node cli/build-register.js"},                              # no generator verb
    {"dev": "nuxt dev", "build:register": "nuxt build"},                                        # not a local file runner
    {"dev": "nuxt dev", "build:register": "node cli/build-register.js", "generate:register": "node cli/build-plugin-data.js"},  # ambiguous
])
def test_ambiguous_scripts_unchanged(tmp_path, scripts):
    _repo(tmp_path, scripts=scripts)
    assert generated_json_script(tmp_path) is None


def test_lifecycle_hook_already_runs_it(tmp_path):
    _repo(tmp_path, scripts={**SCRIPTS, "predev": "npm run build:register"})
    run = StackDetector().analyze(tmp_path, port=8301).run_command or ""
    assert not run.startswith("(npm run build:register")


def test_other_imports_unchanged(tmp_path):
    _repo(tmp_path, config="import x from 'some-package/data.json';\nimport y from '../outside.json';\nexport default {};\n")
    assert generated_json_script(tmp_path) is None
