"""Fix #356: a wasm-only package started natively panics deterministically; the Fix #342 container retry is skipped."""
import pytest

from backend.services import polyglot

RUN = "     Running `target/debug/app`"
EXIT = "error: process didn't exit successfully: `target/debug/app` (exit code: 134)"
WASM = [
    RUN,
    "thread 'main' (7) panicked at js-sys-0.3.107/src/futures/jspi.rs:46:1:",
    "cannot call wasm-bindgen imported functions on non-wasm targets",
    "note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace",
    EXIT,
]


def test_wasm_only_panic_is_not_retried_in_container():
    assert not polyglot.rust_local_exit_signature(WASM)


def test_same_log_without_wasm_message_is_still_retried():
    """No signal -> behaviour is byte-for-byte the Fix #342 one (generic panic + standard backtrace note)."""
    plain = [RUN, "thread 'main' panicked at src/main.rs:35:44:", 'Failed to load settings: "bad path"', WASM[3], EXIT]
    assert polyglot.rust_local_exit_signature(plain)


@pytest.mark.parametrize("variant", ["Cannot call wasm-bindgen imported functions on non-wasm targets", "x " + WASM[2]])
def test_signature_is_case_insensitive_and_position_independent(variant):
    assert not polyglot.rust_local_exit_signature([RUN, variant, EXIT])


def test_plan_returns_none_and_does_not_mark_run(tmp_path, monkeypatch):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "app"\nversion = "0.1.0"\n', encoding="utf-8")
    monkeypatch.setattr(polyglot, "_on_windows", lambda: True)
    monkeypatch.setattr(polyglot.shutil, "which", lambda name, *a, **k: "C:/bin/" + name)
    run: dict = {}
    svc = {"framework": "rust", "run_command": "cargo run", "port": 8301, "working_dir": "."}
    assert polyglot.plan_rust_local_exit_retry(run, WASM, svc, tmp_path) is None
    assert polyglot.RUST_LOCAL_EXIT_RETRY_KEY not in run
