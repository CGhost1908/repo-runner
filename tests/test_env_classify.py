"""Unit and caller-contract tests for backend/services/env_classify.py."""

import pytest

from backend.services.env_classify import (
    DISK_HINT,
    DISK_MARKERS,
    PIPELINE_DISK_MARKERS,
    _TAIL_LINES,
    classify_disk,
)
from backend.services.oom_classify import classify_oom, pick_exit_hint, pick_install_hint
from backend.services.repo_manager import (
    DISK_FULL_MESSAGE,
    _disk_error_detail,
    _is_disk_line,
    classify_disk_error,
)

EXPECTED_DISK_HINT = (
    "Ortamsal (disk): disk alanı yetersiz (No space left on device); "
    "çalışma klasörünün / Docker veri klasörünün bulunduğu sürücüde yer açıp tekrar deneyin."
)


def test_disk_hint_exact_text():
    assert DISK_HINT == EXPECTED_DISK_HINT


@pytest.mark.parametrize("marker", PIPELINE_DISK_MARKERS)
def test_classify_disk_matches_every_pipeline_marker(marker):
    assert classify_disk(["step 1", f"fatal: {marker} while installing", "done"]) == EXPECTED_DISK_HINT


def test_pipeline_vs_clone_disk_markers_difference():
    assert len(PIPELINE_DISK_MARKERS) == 4
    assert len(DISK_MARKERS) == 4
    assert "errno 28" in PIPELINE_DISK_MARKERS
    assert "errno 28" not in DISK_MARKERS
    assert "disk full" in DISK_MARKERS
    assert "disk full" not in PIPELINE_DISK_MARKERS

    # 'disk full' is only in DISK_MARKERS (clone stderr), not in PIPELINE_DISK_MARKERS
    assert classify_disk("error: disk full") is None
    assert classify_disk_error("error: disk full") == DISK_FULL_MESSAGE

    # 'errno 28' is only in PIPELINE_DISK_MARKERS, not in DISK_MARKERS
    assert classify_disk("OSError: [Errno 28]") == EXPECTED_DISK_HINT
    assert classify_disk_error("OSError: [Errno 28]") is None


@pytest.mark.parametrize(
    "log_input",
    [
        "line 1\nnpm ERR! code ENOSPC\nline 3",
        ["line 1", "npm ERR! code ENOSPC", "line 3"],
        ("line 1", "npm ERR! code ENOSPC", "line 3"),
        (ln for ln in ("line 1", "npm ERR! code ENOSPC", "line 3")),
    ],
)
def test_classify_disk_accepts_str_list_tuple_and_generator(log_input):
    assert classify_disk(log_input) == EXPECTED_DISK_HINT


def test_classify_disk_handles_non_str_sequence_elements():
    assert classify_disk([123, None, b"ENOSPC", object()]) == EXPECTED_DISK_HINT
    assert classify_disk([0, None, 404, {"status": "ok"}]) is None


@pytest.mark.parametrize(
    "variant",
    [
        "NO SPACE LEFT ON DEVICE",
        "EnOsPc",
        "THERE IS NOT ENOUGH SPACE ON THE DISK",
        "ErRnO 28",
    ],
)
def test_classify_disk_is_case_insensitive(variant):
    assert classify_disk(variant) == EXPECTED_DISK_HINT


def test_classify_disk_tail_window_exact_40th_line_included():
    assert _TAIL_LINES == 40
    lines = ["OSError: [Errno 28]"] + [f"ok {i}" for i in range(39)]
    assert len(lines) == 40
    assert classify_disk(lines) == EXPECTED_DISK_HINT
    assert classify_disk("\n".join(lines)) == EXPECTED_DISK_HINT


def test_classify_disk_tail_window_41st_line_excluded():
    lines = ["OSError: [Errno 28]"] + [f"ok {i}" for i in range(40)]
    assert len(lines) == 41
    assert classify_disk(lines) is None
    assert classify_disk("\n".join(lines)) is None


@pytest.mark.parametrize(
    "empty_input",
    [
        "",
        "   \n\t\r\n  ",
        [],
        (),
        ["", "   ", "\t"],
    ],
)
def test_classify_disk_empty_and_whitespace_inputs_return_none(empty_input):
    assert classify_disk(empty_input) is None


@pytest.mark.parametrize(
    "benign_line",
    [
        "disk",
        "space",
        "Checking disk space before build",
        "Available free space: 12.4 GB",
        "Disk cache hit rate: 98%",
        "No space reserved for optional cache",
        "OSError: [Errno 2] No such file or directory",
    ],
)
def test_classify_disk_prevents_false_positives_on_plain_disk_or_space_words(benign_line):
    assert classify_disk([benign_line]) is None


def test_classify_disk_handles_crlf_unicode_and_control_characters():
    crlf_log = "Başlatılıyor...\r\n\x1b[31mHata: ENOSPC\x1b[0m\r\nÇıkış: 1\r\n"
    assert classify_disk(crlf_log) == EXPECTED_DISK_HINT

    cr_only_41 = "ENOSPC\r" + "\r".join(f"satır {i} ğüşiöç 🚀" for i in range(40))
    assert classify_disk(cr_only_41) is None

    weird_chars = ["kurulum \x00 devam", "⚠️ There is not enough space on the disk.  disk alanı dolu"]
    assert classify_disk(weird_chars) == EXPECTED_DISK_HINT


def test_oom_classify_pick_install_and_exit_hint_prefer_disk_over_oom_and_usage():
    lines = [
        "FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap",
        "OSError: [Errno 28] No space left on device",
        "usage: app [--port PORT]",
    ]
    assert pick_install_hint(lines, exit_code=137) == EXPECTED_DISK_HINT
    assert pick_exit_hint(lines, exit_code=137) == EXPECTED_DISK_HINT


def test_oom_classify_falls_back_to_oom_when_disk_marker_outside_tail_window():
    lines = ["ENOSPC: no space left on device"] + [f"log {i}" for i in range(40)] + ["MemoryError"]
    assert classify_disk(lines) is None
    expected_oom = classify_oom(lines, exit_code=1)
    assert expected_oom is not None and expected_oom.startswith("Ortamsal (bellek)")
    assert pick_install_hint(lines, exit_code=1) == expected_oom
    assert pick_exit_hint(lines, exit_code=1) == expected_oom


def test_classify_disk_multiline_list_element_and_split_marker():
    multiline_elem = "ENOSPC\n" + "\n".join(f"ok {i}" for i in range(45))
    # As a single str, splitlines() pushes ENOSPC beyond the 40-line tail window.
    assert classify_disk(multiline_elem) is None
    # As a 1-element list, lines[-40:] keeps the whole element, so ENOSPC still matches.
    assert classify_disk([multiline_elem]) == EXPECTED_DISK_HINT

    # A marker split across two list elements is separated by '\n' and must not match.
    assert classify_disk(["no space left", "on device"]) is None


@pytest.mark.parametrize("marker", DISK_MARKERS)
def test_repo_manager_matches_every_disk_marker(marker):
    assert _is_disk_line(f"fatal: {marker}") is True
    assert classify_disk_error(f"error: {marker.upper()}") == DISK_FULL_MESSAGE


def test_repo_manager_caller_contract_uses_disk_markers():
    stderr = "Cloning into 'repo'...\nfatal: write error: Disk Full\nfatal: index-pack failed"
    assert _is_disk_line("fatal: Disk Full") is True
    assert _is_disk_line("fatal: authentication failed") is False
    assert classify_disk_error(stderr) == DISK_FULL_MESSAGE
    assert _disk_error_detail(stderr) == "fatal: write error: Disk Full"
    assert _disk_error_detail(stderr, limit=12) == "fatal: write"
