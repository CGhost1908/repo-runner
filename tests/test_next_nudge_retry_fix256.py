"""Fix #256: Next CLI one-shot upgrade nudge (evidence: next@16.4.2 dist/lib/upgrade/nudge.js allowNudgeRetry) -> one same-command retry."""
from backend.services import next_nudge_retry as nn

LOG = ["Your version of Next.js is affected by a known security vulnerability.",
       "This command stopped to show the upgrade recommendation. Retry the same command to continue the original task.",
       "[ERROR] Application process exited unexpectedly (Exit code: 1)."]
SVC = {"framework": "nextjs", "install_command": "npm install", "run_command": "npm run dev -- --port 8301", "port": 8301}


def test_signature_retry_keeps_exact_command_and_skips_install():
    run = {}
    out = nn.plan_retry(run, LOG, SVC)
    assert out is not None and out["run_command"] == SVC["run_command"] and out["install_command"] is None
    assert run[nn.RETRY_KEY] is True


def test_retry_is_bounded_to_one():
    run = {}
    assert nn.plan_retry(run, LOG, SVC) is not None
    assert nn.plan_retry(run, LOG, SVC) is None


def test_other_failures_and_partial_text_do_not_retry():
    run = {}
    assert nn.plan_retry(run, ["Error: Cannot find module 'x'"], SVC) is None
    assert nn.plan_retry(run, ["We strongly recommend you upgrade Next.js."], SVC) is None  # uyari tek basina durdurma degil
    assert nn.plan_retry(run, LOG, {**SVC, "run_command": ""}) is None
    assert run == {}


def test_input_service_and_log_are_not_modified():
    svc, lines = dict(SVC), list(LOG)
    nn.plan_retry({}, lines, svc)
    assert svc == SVC and lines == LOG  # uyari satirlari gunlukte kalir
