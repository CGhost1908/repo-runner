"""Fix #799: `--host` tanimayan uygulama (mx-space/core)."""
from backend.services import rejected_host_retry as rule

LOG = ["[dev] built in 3448ms -> starting server (boot+migrate)", "error: unknown option '--host'", "(Did you mean --port?)"]
DOCKER = 'docker run --rm node:24 sh -c "pnpm install && pnpm run dev --port 8308 --host 0.0.0.0"'


def test_drops_only_the_added_host_option():
    run = {}
    out = rule.plan_retry(run, LOG, {"run_command": DOCKER, "install_command": "x"})
    assert out["run_command"] == 'docker run --rm node:24 sh -c "pnpm install && pnpm run dev --port 8308"'
    assert out["install_command"] is None and run[rule.RETRY_KEY]


def test_removes_a_separator_left_empty():
    assert rule.plan_retry({}, LOG, {"run_command": "npm run dev -- --host 0.0.0.0"})["run_command"] == "npm run dev"
    kept = rule.plan_retry({}, LOG, {"run_command": "npm run dev -- --host 0.0.0.0 --port 8301"})
    assert kept["run_command"] == "npm run dev -- --port 8301"


def test_runs_once_and_needs_both_signature_and_our_option():
    assert rule.plan_retry({rule.RETRY_KEY: True}, LOG, {"run_command": DOCKER}) is None
    assert rule.plan_retry({}, ["error: unknown option '--hostile'"], {"run_command": DOCKER}) is None
    assert rule.plan_retry({}, ["error: unknown option '--port'"], {"run_command": DOCKER}) is None
    assert rule.plan_retry({}, LOG, {"run_command": "npm run dev"}) is None


def test_rule_is_wired_into_the_retry_chain():
    import inspect
    from backend.api import routes
    assert "_try_rejected_host_retry,  # Fix #799" in inspect.getsource(routes)
