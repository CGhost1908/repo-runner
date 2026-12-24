"""Fix #654: derlenemeyen Rust ve 137 ile olen kosu yanlis sinifa dusmesin (glossary-rs, openwaka, rust-ui e7d2f80)."""
from tools.trials.classify import classify_log


def test_rust_compile_error_is_not_a_database_problem():
    lines = ["note: required for `(Json<GlossaryRequest>, Data<Pool<ConnectionManager<_>>>)` to implement `FromRequest`",
             "[SIDECAR] postgres :5432 (in pod) ready", "sqlalchemy OperationalError alintisi",
             "error: could not compile `glossary` (lib) due to 3 previous errors"]
    assert classify_log(lines, "start") == "build_failed"


def test_kill_is_memory_even_with_an_engine_warning():
    lines = ['[WARN] Unsupported engine for apps/web: wanted: {"node":"26.x"} (current: {"node":"24.19.0"})',
             "[ERROR] Application process exited unexpectedly (Exit code: 137)."]
    assert classify_log(lines, "start") == "oom"
    assert classify_log(lines[:1], "start") == "node_engine_mismatch"
