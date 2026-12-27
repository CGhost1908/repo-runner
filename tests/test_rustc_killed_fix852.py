"""Fix #852: rustc bellekten olduruldu, sinyal `Caused by` satirinda (intelligentwolf/WolfStack 9265f66)."""
from backend.services import rust_build_retry as rb

CMD = "docker run --rm -e CARGO_BUILD_JOBS=2 -v x:/app rust:1 sh -c cargo run"
KILLED = "  process didn't exit successfully: `/usr/local/rustup/toolchains/1.100.1/bin/rustc --crate-name wolfstack src/main.rs` (signal: 9, SIGKILL: kill)"
LOG = ['error: could not compile `wolfstack` (bin "wolfstack")', "", "Caused by:", KILLED,
       "[ERROR] Application process exited unexpectedly (Exit code: 101)."]
SVC = {"framework": "rust_docker", "run_command": CMD, "working_dir": "."}


def test_killed_compiler_continues_once_with_a_single_job(tmp_path):
    run = {}
    svc, note = rb.plan_retry(run, LOG, SVC, tmp_path)
    assert "-e CARGO_BUILD_JOBS=1 " in svc["run_command"] and "bellek" in note
    assert rb.plan_retry(run, LOG, svc, tmp_path) is None


def test_a_killed_application_is_not_a_build_failure(tmp_path):
    app = "  process didn't exit successfully: `target/debug/wolfstack` (signal: 9, SIGKILL: kill)"
    assert rb.plan_retry({}, [app], SVC, tmp_path) is None
