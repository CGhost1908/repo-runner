"""Fix #277: `(A || echo ...) && B` zinciri kabuksuz sarmalayicida calisir (nuxt-content/nuxt-llms: FileNotFoundError '(pnpm')."""
import json
import subprocess
import sys

from backend.services.node_pm import resolve_node_cmd

PY = sys.executable


def _steps(argv):
    assert argv[0] == sys.executable and argv[1] == "-c"
    return argv[2], json.loads(argv[3])


def test_group_becomes_alternatives_without_paren_tokens():
    argv = resolve_node_cmd(["(npm", "run", "prep", "||", "echo", "WARNING:", "prep", "failed)", "&&", "npm", "run", "dev"])
    _, steps = _steps(argv)
    assert isinstance(steps[0], dict) and len(steps[0]["alt"]) == 2
    assert not any(t.startswith("(") or t.endswith(")") for a in steps[0]["alt"] for t in a)
    assert steps[0]["alt"][1] == ["echo", "WARNING:", "prep", "failed"]
    assert isinstance(steps[1], list) and steps[1][-1] == "dev"


def _run(runner, steps):
    return subprocess.run([PY, "-c", runner, json.dumps(steps)], capture_output=True, text=True)


def test_failed_first_alternative_falls_back_and_chain_continues():
    runner, _ = _steps(resolve_node_cmd(["a", "&&", "b"]))
    fail, ok = [PY, "-c", "raise SystemExit(4)"], [PY, "-c", "print('STARTED')"]
    r = _run(runner, [{"alt": [fail, ["echo", "WARNING:", "x", "failed"]]}, ok])
    assert r.returncode == 0 and "WARNING: x failed" in r.stdout and "STARTED" in r.stdout


def test_successful_first_alternative_skips_fallback():
    runner, _ = _steps(resolve_node_cmd(["a", "&&", "b"]))
    r = _run(runner, [{"alt": [[PY, "-c", "print('PREP')"], ["echo", "NEVER"]]}, [PY, "-c", "print('STARTED')"]])
    assert "PREP" in r.stdout and "NEVER" not in r.stdout and "STARTED" in r.stdout


def test_all_alternatives_failing_stops_chain():
    runner, _ = _steps(resolve_node_cmd(["a", "&&", "b"]))
    bad = [PY, "-c", "raise SystemExit(5)"]
    r = _run(runner, [{"alt": [bad, bad]}, [PY, "-c", "print('NO')"]])
    assert r.returncode == 5 and "NO" not in r.stdout


def test_plain_chain_unchanged():
    _, steps = _steps(resolve_node_cmd(["npm", "run", "build", "&&", "npm", "start"]))
    assert all(isinstance(s, list) for s in steps) and len(steps) == 2
