"""Fix #330: zincirin ortasindaki `KEY=VALUE cmd` adimi kabuksuz sarmalayicida env olarak verilir (Nerimity bicimi)."""
import json
import subprocess
import sys

from backend.services.node_pm import resolve_node_cmd

PY = sys.executable


def test_mid_chain_env_assignment_is_not_a_program_name():
    argv = resolve_node_cmd(["pnpm", "run", "gen", "&&", "PORT=8301", "pnpm", "exec", "prisma", "generate", "&&", "pnpm", "run", "dev"])
    steps = json.loads(argv[3])
    assert isinstance(steps[1], dict) and steps[1]["env"] == {"PORT": "8301"}
    argv_step = steps[1]["alt"][0]
    assert not any(t.startswith("PORT=") for t in argv_step) and "prisma" in argv_step
    assert isinstance(steps[2], list) and steps[2][-1] == "dev"  # env'siz adimlar degismez


def test_runner_passes_env_to_the_step_only(tmp_path):
    argv = resolve_node_cmd(["a", "&&", "b"])
    probe = [PY, "-c", "import os;print('PORT=' + os.environ.get('PORT', 'unset'))"]
    steps = [{"alt": [probe], "env": {"PORT": "8301"}}, probe]
    r = subprocess.run([PY, "-c", argv[2], json.dumps(steps)], capture_output=True, text=True)
    assert r.returncode == 0
    lines = [ln for ln in r.stdout.splitlines() if ln.startswith("PORT=")]
    assert lines[0] == "PORT=8301" and lines[1] in ("PORT=unset", "PORT=" + __import__("os").environ.get("PORT", "unset"))


def test_plain_chain_unchanged():
    steps = json.loads(resolve_node_cmd(["npm", "run", "build", "&&", "npm", "start"])[3])
    assert all(isinstance(s, list) for s in steps)
