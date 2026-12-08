"""Fix #103: adapt_commands drops '--' for every script under pnpm/yarn/bun and is idempotent.

Pure string tests plus one StackDetector run on tmp_path; no network, Docker or subprocess.
"""
import json

import pytest

from backend.services.node_pm import adapt_commands

NON_NPM = ["pnpm", "yarn", "bun"]


def _run(cmd, pm):
    return adapt_commands({"install_command": "npm install", "run_command": cmd}, pm)["run_command"]


@pytest.mark.parametrize("pm", NON_NPM)
def test_angular_start_drops_separator(pm):
    out = _run("npm start -- --host 0.0.0.0 --port 4200", pm)
    assert out == f"{pm} start --host 0.0.0.0 --port 4200"
    assert " -- " not in out


def test_matched_script_with_colon_drops_separator():
    assert _run("npm run start:dev -- --port 3000", "pnpm") == "pnpm run start:dev --port 3000"


def test_port_prefix_preserved():
    assert _run("PORT=3000 npm start", "yarn") == "PORT=3000 yarn start"


def test_chained_cd_command():
    assert _run("cd web && npm run dev -- --port 5173", "pnpm") == "cd web && pnpm run dev --port 5173"


@pytest.mark.parametrize("cmd", [
    "npm install", "npm start -- --host 0.0.0.0 --port 4200", "npm run start:dev -- --port 3000",
    "PORT=3000 npm start", "cd web && npm run dev -- --port 5173", "npm ci",
])
@pytest.mark.parametrize("pm", NON_NPM)
def test_idempotent(cmd, pm):
    info = {"install_command": "npm install", "run_command": cmd}
    once = adapt_commands(info, pm)
    assert adapt_commands(once, pm) == once


@pytest.mark.parametrize("cmd", ["pnpm install", "pnpm start", "yarn run dev", "yarn install", "pnpm run dev"])
@pytest.mark.parametrize("pm", NON_NPM)
def test_already_converted_inputs_unchanged(cmd, pm):
    out = adapt_commands({"install_command": cmd, "run_command": cmd}, pm)
    assert out == {"install_command": cmd, "run_command": cmd}
    assert "ppnpm" not in str(out) and "yyarn" not in str(out)


@pytest.mark.parametrize("pm", NON_NPM)
def test_npx_untouched(pm):
    assert _run("npx vite --port 1", pm) == "npx vite --port 1"


@pytest.mark.parametrize("pm", ["pnpm", "yarn"])
def test_npm_ci_kept_verbatim(pm):
    # Decision (Fix #103): pnpm/yarn/bun have no equivalent 'ci' subcommand, so npm ci is not rewritten.
    out = adapt_commands({"install_command": "npm ci", "run_command": "npm start"}, pm)
    assert out["install_command"] == "npm ci"
    assert f"{pm} ci" not in str(out)


def test_npm_returns_same_object():
    base = {"install_command": "npm install", "run_command": "npm start -- --port 1"}
    assert adapt_commands(base, "npm") is base


@pytest.mark.parametrize("value", [None, ""])
@pytest.mark.parametrize("pm", NON_NPM)
def test_empty_commands_do_not_crash(value, pm):
    out = adapt_commands({"install_command": value, "run_command": value}, pm)
    assert out == {"install_command": value, "run_command": value}


def test_scoped_or_path_npm_not_rewritten():
    assert _run("node_modules/.bin/npm start", "pnpm") == "node_modules/.bin/npm start"


def test_stack_detector_angular_pnpm_has_no_separator(tmp_path):
    from backend.services.detector import StackDetector
    (tmp_path / "pnpm-lock.yaml").write_text("", encoding="utf-8")
    pkg = {"name": "ng-app", "scripts": {"start": "ng serve"}, "dependencies": {"@angular/core": "^17.0.0"}}
    (tmp_path / "package.json").write_text(json.dumps(pkg), encoding="utf-8")
    info = StackDetector().analyze(tmp_path)
    assert info.run_command is not None
    assert info.run_command.startswith("pnpm start")
    assert " -- " not in info.run_command
    assert "--host 0.0.0.0" in info.run_command
