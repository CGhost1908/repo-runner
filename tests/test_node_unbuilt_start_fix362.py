"""Fix #362: `nuxt start` / `next start` without a production build -> the repo's own build script runs first."""
import json
from pathlib import Path

import pytest

from backend.services.detector import StackDetector
from backend.services.node_unbuilt_start import unbuilt_start_build_script, with_unbuilt_start_build

SCRIPTS = {
    "dev": "nuxt dev",
    "start": "nuxt start",
    "build": "npm run build-without-nuxt && npm run build:nuxt",
    "build-without-nuxt": "npm run build:register",
    "build:register": "node cli/build-register.js",
    "build:nuxt": "nuxt build",
}


def _repo(tmp_path: Path, scripts=SCRIPTS, dep="nuxt", built=None):
    (tmp_path / "package.json").write_text(json.dumps(
        {"name": "site", "dependencies": {dep: "^2"}, "scripts": scripts}), encoding="utf-8")
    (tmp_path / "package-lock.json").write_text("{}", encoding="utf-8")
    if built:
        (tmp_path / built).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / built).write_text("x", encoding="utf-8")
    return tmp_path / "package.json"


def test_unique_tool_build_script_runs_before_start(tmp_path):
    pkg = _repo(tmp_path)
    assert unbuilt_start_build_script(tmp_path) == "build:nuxt"
    assert with_unbuilt_start_build(pkg, "npm", "npm start") == "npm run build:nuxt && npm start"


def test_env_prefix_and_generator_chain_are_kept(tmp_path):
    pkg = _repo(tmp_path)
    cmd = "(npm run build:register || echo WARNING: x) && PORT=8301 npm start"
    assert with_unbuilt_start_build(pkg, "npm", cmd) == (
        "(npm run build:register || echo WARNING: x) && npm run build:nuxt && PORT=8301 npm start")


def test_plain_build_script_is_preferred(tmp_path):
    scripts = {"start": "next start", "build": "next build", "other": "next build --debug"}
    pkg = _repo(tmp_path, scripts, dep="next")
    assert with_unbuilt_start_build(pkg, "pnpm", "pnpm run start") == "pnpm run build && pnpm run start"


def test_detector_hook_adds_the_build(tmp_path):
    _repo(tmp_path)
    run = StackDetector().analyze(tmp_path, port=8301).run_command
    assert "npm run build:nuxt" in run
    assert run.index("npm run build:nuxt") < run.rindex("start")


@pytest.mark.parametrize("built", [".nuxt/dist/server/server.js"])
def test_existing_build_means_no_change(tmp_path, built):
    pkg = _repo(tmp_path, built=built)
    assert unbuilt_start_build_script(tmp_path) is None
    assert with_unbuilt_start_build(pkg, "npm", "npm start") == "npm start"


def test_next_build_marker(tmp_path):
    scripts = {"start": "next start", "build": "next build"}
    pkg = _repo(tmp_path, scripts, dep="next", built=".next/BUILD_ID")
    assert with_unbuilt_start_build(pkg, "npm", "npm start") == "npm start"


@pytest.mark.parametrize("scripts", [
    {"start": "nuxt start", "build:a": "nuxt build", "build:b": "nuxt build --modern"},   # ambiguous
    {"start": "nuxt start", "build": "npm run a && npm run b"},                           # no plain tool build
    {"start": "nuxt start && echo hi", "build:nuxt": "nuxt build"},                       # start is a chain
    {"start": "node server.js", "build:nuxt": "nuxt build"},                              # start is not nuxt/next
    {"start": "nuxt start", "build:nuxt": "next build"},                                  # other tool's build
    {"start": "nuxt start", "build:nuxt": "nuxt build", "prestart": "npm run build:nuxt"},  # hook already builds
])
def test_unsure_signals_leave_command_unchanged(tmp_path, scripts):
    pkg = _repo(tmp_path, scripts)
    assert unbuilt_start_build_script(tmp_path) is None
    assert with_unbuilt_start_build(pkg, "npm", "npm start") == "npm start"


def test_custom_build_dir_is_unsure(tmp_path):
    pkg = _repo(tmp_path)
    (tmp_path / "nuxt.config.js").write_text("export default { buildDir: 'out' }", encoding="utf-8")
    assert with_unbuilt_start_build(pkg, "npm", "npm start") == "npm start"


def test_dev_command_and_unknown_pm_unchanged(tmp_path):
    pkg = _repo(tmp_path)
    assert with_unbuilt_start_build(pkg, "npm", "npm run dev") == "npm run dev"
    assert with_unbuilt_start_build(pkg, "bun", "bun start") == "bun start"
    assert with_unbuilt_start_build(pkg, "npm", None) is None
