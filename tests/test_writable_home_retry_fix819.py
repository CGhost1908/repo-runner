"""Fix #819: imajdaki kullanicinin ev klasoru yoksa gecici ev klasoru verilir (davefx/clipboardwire)."""
import inspect

import pytest

from backend.services import writable_home_retry as rule

LINE = ('initializing rolling file appender failed: InitError { context: "failed to create log directory", source: '
        'Os { code: 13, kind: PermissionDenied, message: "Permission denied" } }')
CMD = {"run_command": "docker run --rm --name rr_x -p 8308:8484 rr_x", "install_command": "docker build -t rr_x ."}


@pytest.mark.parametrize("line", [LINE, "Error: EACCES: permission denied, mkdir '/home/app/.cache'", "mkdir /nonexistent/.config: permission denied"])
def test_temporary_home_is_given_once(line):
    run = {}
    out = rule.plan_retry(run, [line], CMD)
    assert out["run_command"].startswith("docker run -e HOME=/tmp --rm ") and out["install_command"] is None
    assert rule.plan_retry(run, [line], CMD) is None


@pytest.mark.parametrize("line, command", [
    ("mkdir /data/db: permission denied", CMD["run_command"]),
    ("Permission denied (publickey)", CMD["run_command"]),
    (LINE, "cargo run"),
    (LINE, "docker run -e HOME=/data rr_x"),
])
def test_other_cases_are_left_alone(line, command):
    assert rule.plan_retry({}, [line], {"run_command": command}) is None


def test_rule_is_wired_into_the_retry_chain():
    from backend.api import routes
    assert "_try_writable_home_retry,  # Fix #819" in inspect.getsource(routes)
