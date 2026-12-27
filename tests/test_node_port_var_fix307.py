"""Fix #307: a script reading an app-specific `${X_PORT:-N}` gets the tool port in that variable too (PORT alone is not read)."""
import json
from pathlib import Path

import pytest

from backend.services.detector import StackDetector
from backend.services.node_pm import containerize_node_service
from backend.services.node_port_var import app_port_var, with_app_port_var

SCRIPTS = {
    "dev": 'dotenv -- concurrently -k "pnpm run dev:ui" "pnpm run dev:api"',
    "dev:api": "pnpm --filter ./packages/api start:dev",
    "dev:ui": "wait-on tcp:${APPX_PORT:-3000} && pnpm --filter ./packages/ui dev",
}


def _pkg(tmp_path: Path, scripts: dict):
    (tmp_path / "package.json").write_text(json.dumps({"name": "m", "scripts": scripts}), encoding="utf-8")


def test_wait_on_var_found_through_script_chain(tmp_path):
    _pkg(tmp_path, SCRIPTS)
    assert app_port_var(tmp_path, "pnpm run dev") == "APPX_PORT"
    assert with_app_port_var(tmp_path, "PORT=8301 pnpm run dev", 8301) == "APPX_PORT=8301 PORT=8301 pnpm run dev"


def test_detector_adds_var_to_local_command(tmp_path):
    _pkg(tmp_path, SCRIPTS)
    info = StackDetector().analyze(tmp_path, port=8301)
    assert "APPX_PORT=8301" in info.run_command


def test_container_gets_dash_e(tmp_path):
    _pkg(tmp_path, SCRIPTS)
    out = containerize_node_service({"port": 8301, "run_command": "pnpm run dev", "install_command": "pnpm install",
                                     "framework": "node"}, tmp_path, 22)
    assert "-e APPX_PORT=8301 " in out["run_command"] and "-e PORT=8301 " in out["run_command"]


@pytest.mark.parametrize("scripts", [
    {"dev": "vite"},                                                               # no variable
    {"dev": "wait-on tcp:${PORT:-3000} && vite"},                                  # plain PORT is already given
    {"dev": "vite --port ${DB_PORT:-5432}"},                                       # external service port
    {"dev": "x ${A_PORT:-1000} ${B_PORT:-2000}"},                                  # ambiguous: two candidates
    {"dev": "APPX_PORT=9 wait-on tcp:${APPX_PORT:-3000}"},                         # script already assigns it
    {"dev": "vite", "other": "wait-on tcp:${APPX_PORT:-3000}"},                    # not reachable from dev
])
def test_no_signal_leaves_command_unchanged(tmp_path, scripts):
    _pkg(tmp_path, scripts)
    assert app_port_var(tmp_path, "pnpm run dev") is None
    assert with_app_port_var(tmp_path, "pnpm run dev", 8301) == "pnpm run dev"
