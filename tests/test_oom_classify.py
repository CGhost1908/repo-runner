"""Unit tests for Fix #53 OOM classification and exit hint precedence."""

from backend.services.oom_classify import classify_oom, pick_exit_hint
from backend.services.readme_args import diagnose_early_exit


def _assert_turkish_oom_message(msg: str | None, expected_pattern: str) -> None:
    assert msg is not None
    assert msg.startswith("Ortamsal (bellek):")
    assert expected_pattern in msg
    assert "NODE_OPTIONS=--max-old-space-size" in msg


def test_node_oom_patterns():
    for pattern in (
        "FATAL ERROR: Ineffective mark-compacts near heap limit Allocation failed - JavaScript heap out of memory",
        "FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory",
        "Allocation failed - JavaScript heap",
    ):
        msg = classify_oom(["npm ERR! code ELIFECYCLE", pattern], exit_code=1)
        assert msg is not None
        assert msg.startswith("Ortamsal (bellek):")
        assert "NODE_OPTIONS=--max-old-space-size" in msg
    _assert_turkish_oom_message(
        classify_oom(["FATAL ERROR: Reached heap limit"]),
        "FATAL ERROR: Reached heap limit",
    )


def test_python_memory_error():
    msg = classify_oom(
        [
            "Traceback (most recent call last):",
            '  File "app.py", line 12, in <module>',
            "    data = [0] * (10**10)",
            "MemoryError: Unable to allocate 74.5 GiB",
        ],
        exit_code=1,
    )
    _assert_turkish_oom_message(msg, "MemoryError")

    single_line = classify_oom("Traceback (most recent call last): ... MemoryError")
    _assert_turkish_oom_message(single_line, "MemoryError")


def test_rust_c_memory_allocation_failed():
    msg = classify_oom(
        ["memory allocation of 2147483648 bytes failed", "error: process didn't exit successfully"],
        exit_code=101,
    )
    _assert_turkish_oom_message(msg, "memory allocation of 2147483648 bytes failed")


def test_java_out_of_memory_error():
    msg = classify_oom(
        ['Exception in thread "main" java.lang.OutOfMemoryError: Java heap space'],
        exit_code=1,
    )
    _assert_turkish_oom_message(msg, "java.lang.OutOfMemoryError")


def test_dotnet_out_of_memory_exception():
    msg = classify_oom(
        ["Unhandled exception. System.OutOfMemoryException: Exception of type 'System.OutOfMemoryException' was thrown."],
        exit_code=134,
    )
    _assert_turkish_oom_message(msg, "OutOfMemoryException")


def test_exit_137_oom():
    msg = classify_oom(["starting server...", "unexpected EOF"], exit_code=137)
    _assert_turkish_oom_message(msg, "exit 137")


def test_killed_with_oomkilled_and_bare_killed_negative():
    assert classify_oom(["sh: line 1: 42 Killed"], exit_code=1) is None

    msg = classify_oom(
        ["container Killed", "reason: OOMKilled (oom-kill invoked)"],
        exit_code=1,
    )
    _assert_turkish_oom_message(msg, "OOMKilled")


def test_negative_in_memory_cache_and_normal_exit():
    assert classify_oom(["INFO: in-memory cache enabled"], exit_code=0) is None
    assert classify_oom(["INFO: in-memory cache enabled"], exit_code=1) is None


def test_negative_memory_config_line_and_none_exit():
    assert classify_oom(["config: memory: 512MB, workers: 2"], exit_code=None) is None
    assert classify_oom(["Application started successfully."], exit_code=0) is None


def test_usage_regression_not_classified_as_oom():
    lines = ["usage: mytool --foo", "error: the following arguments are required: --foo"]
    assert classify_oom(lines, exit_code=2) is None
    usage_hint = diagnose_early_exit("\n".join(lines))
    assert usage_hint is not None
    assert pick_exit_hint(lines, exit_code=2) == usage_hint


def test_precedence_oom_wins_over_usage_hint():
    combined = [
        "usage: mytool --foo",
        "FATAL ERROR: Reached heap limit",
    ]
    hint = pick_exit_hint(combined, exit_code=1)
    _assert_turkish_oom_message(hint, "FATAL ERROR: Reached heap limit")
