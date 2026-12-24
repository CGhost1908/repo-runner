"""Fix #342: a local cargo app that compiled and started but exited non-zero is retried ONCE in the rust image."""
from pathlib import Path

import pytest

from backend.services import polyglot

PANIC = [
    "    Finished `dev` profile [unoptimized + debuginfo] target(s) in 23.09s",
    "     Running `target\\debug\\app.exe`",
    "[WARN]  | settings.rs:119 | Config path './config.json' is outside working directory",
    "thread 'main' panicked at src\\main.rs:35:44:",
    "Failed to load settings: \"Config path outside working directory\"",
    "error: process didn't exit successfully: `target\\debug\\app.exe` (exit code: 101)",
    "[ERROR] Application process exited unexpectedly (Exit code: 101).",
]
SVC = {"framework": "rust", "install_command": "cargo build", "run_command": "PORT=8301 cargo run", "port": 8301,
       "working_dir": "."}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "app"\nversion = "0.1.0"\n', encoding="utf-8")
    monkeypatch.setattr(polyglot, "_on_windows", lambda: True)
    monkeypatch.setattr(polyglot.shutil, "which", lambda name, *a, **k: "C:/bin/" + name)
    return tmp_path


def test_signature_needs_run_line_and_nonzero_exit():
    assert polyglot.rust_local_exit_signature(PANIC)
    assert not polyglot.rust_local_exit_signature(PANIC[:1] + PANIC[2:])  # never started: no `Running` line
    assert not polyglot.rust_local_exit_signature(PANIC[:2])  # still running / no exit line
    assert not polyglot.rust_local_exit_signature(["error: could not compile `x`", "process didn't exit successfully"])


@pytest.mark.parametrize("needle", ["config.toml not found", "DATABASE_URL must be set", "Connection refused (os error 111)",
                                    "Address already in use (os error 98)", "missing field `api_key`"])
def test_missing_input_or_busy_port_is_not_retried(needle):
    lines = PANIC[:3] + [f"thread 'main' panicked: {needle}"] + PANIC[5:]
    assert not polyglot.rust_local_exit_signature(lines)


def test_retries_once_in_rust_container(repo):
    run = {}
    out = polyglot.plan_rust_local_exit_retry(run, PANIC, SVC, repo)
    assert out and out["framework"] == "rust_docker" and out["run_command"].startswith("docker run")
    assert "rust:1" in out["run_command"] and out["install_command"] is None
    assert run[polyglot.RUST_LOCAL_EXIT_RETRY_KEY] == "rust_docker"
    assert polyglot.plan_rust_local_exit_retry(run, PANIC, SVC, repo) is None  # upper bound 1


def test_unchanged_elsewhere(repo, monkeypatch):
    assert polyglot.plan_rust_local_exit_retry({}, PANIC[:2], SVC, repo) is None  # no signature
    assert polyglot.plan_rust_local_exit_retry({}, PANIC, {**SVC, "framework": "rust_docker"}, repo) is None
    assert polyglot.plan_rust_local_exit_retry({}, PANIC, {**SVC, "working_dir": "sub"}, repo) is None
    monkeypatch.setattr(polyglot, "_on_windows", lambda: False)
    assert polyglot.plan_rust_local_exit_retry({}, PANIC, SVC, repo) is None
    monkeypatch.setattr(polyglot, "_on_windows", lambda: True)
    monkeypatch.setattr(polyglot.shutil, "which", lambda name, *a, **k: None if name == "docker" else "x")
    assert polyglot.plan_rust_local_exit_retry({}, PANIC, SVC, repo) is None  # no Docker


def test_default_detection_stays_local(repo):
    info = polyglot.analyze_polyglot(repo, 8301, [], [])
    assert info.framework == "rust"
    assert polyglot.analyze_polyglot(repo, 8301, [], [], force_container=True).framework == "rust_docker"


def test_standard_backtrace_note_is_not_missing_input():
    """Rust her panikte `RUST_BACKTRACE=1 environment variable` notunu yazar; kairos-rs'te kural bu yuzden hic calismadi."""
    log = [
        "     Running `target\\debug\\kairos-gateway.exe`",
        "thread 'main' (119940) panicked at crates\\kairos-gateway\\src\\main.rs:35:44:",
        'Failed to load settings: "Config path outside working directory"',
        "note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace",
        "error: process didn't exit successfully: `target\\debug\\kairos-gateway.exe` (exit code: 101)",
    ]
    assert polyglot.rust_local_exit_signature(log)
    assert not polyglot.rust_local_exit_signature(log[:2] + ["PORT environment variable is not set"] + log[3:])
