"""Guard (Madde 10b, nuxt-modules/mcp-toolkit): in a chained node command the PORT=<n> assignment stays at the FRONT.

Chains (`a && b`) run in a shell-less Python wrapper (node_pm._chain_argv); process_runner strips the leading KEY=VALUE
tokens into the process env, so the value reaches EVERY step. A `PORT=` in the middle of a chain would be executed as a
program name. The mcp-toolkit :3000 listener therefore comes from turbo's strict env mode dropping PORT, not from the
placement, and no command-shape change is made for it.
"""
import json
from pathlib import Path

from backend.services import node_pm
from backend.services.detector import StackDetector


def _w(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def test_port_prefix_stays_in_front_of_workspace_builds(tmp_path):
    _w(tmp_path / "pnpm-workspace.yaml", "packages:\n  - 'api'\n")
    (tmp_path / "pnpm-lock.yaml").write_text("", encoding="utf-8")
    _w(tmp_path / "package.json", {"name": "root", "private": True, "scripts": {"start": "pnpm --filter @a/api start"}})
    _w(tmp_path / "api" / "package.json", {"name": "@a/api", "scripts": {"build": "tsc", "start": "node dist/server.js"}})
    cmd = StackDetector()._inspect_package_json(tmp_path / "package.json", 8308)["run_command"]
    assert cmd.startswith("PORT=8308 pnpm --filter @a/api run build && ") and cmd.count("PORT=") == 1


def test_chain_runner_never_sees_an_env_assignment_as_a_program():
    argv = node_pm.resolve_node_cmd(["npm", "run", "build", "&&", "npm", "start"])
    steps = json.loads(argv[-1])
    assert all("=" not in s[0] for s in steps)
