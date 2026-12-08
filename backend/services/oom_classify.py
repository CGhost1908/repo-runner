"""Pure out-of-memory (OOM) failure classifier for process logs and exit codes (Fix #53)."""

import re
from typing import Optional, Sequence, Union

from backend.services.env_classify import classify_disk
from backend.services.readme_args import diagnose_early_exit

_OOM_TEMPLATE = (
    "Ortamsal (bellek): süreç belleği tükendiği için durdu ({pattern}). "
    "Diğer uygulamaları kapatıp yeniden deneyin; Node için "
    "NODE_OPTIONS=--max-old-space-size değeri artırılabilir."
)

_LITERAL_PATTERNS = (
    "JavaScript heap out of memory",
    "FATAL ERROR: Reached heap limit",
    "Allocation failed - JavaScript heap",
    "java.lang.OutOfMemoryError",
    "OutOfMemoryException",
)

_RUST_C_ALLOC_RE = re.compile(r"memory allocation of \d+ bytes failed")
_TRACEBACK_MEMERR_RE = re.compile(r"Traceback\b.*\bMemoryError\b")
_KILLED_RE = re.compile(r"\bKilled\b")
_OOM_KILL_RE = re.compile(r"OOMKilled|oom-kill", re.IGNORECASE)


def _normalize_lines(lines: Union[Sequence[str], str]) -> list[str]:
    if isinstance(lines, str):
        return lines.splitlines()
    return [str(line) for line in lines]


def _find_oom_pattern(lines: Union[Sequence[str], str], exit_code: Optional[int]) -> Optional[str]:
    line_list = _normalize_lines(lines)
    full_text = "\n".join(line_list)

    for pattern in _LITERAL_PATTERNS:
        if pattern in full_text:
            return pattern

    for line in line_list:
        stripped = line.strip()
        if stripped.startswith("MemoryError") or _TRACEBACK_MEMERR_RE.search(stripped):
            return "MemoryError"

    rust_match = _RUST_C_ALLOC_RE.search(full_text)
    if rust_match:
        return rust_match.group(0)

    if _KILLED_RE.search(full_text):
        oom_match = _OOM_KILL_RE.search(full_text)
        if oom_match:
            return f"Killed ({oom_match.group(0)})"

    if exit_code == 137:
        return "exit 137"

    return None


def classify_oom(
    lines: Union[Sequence[str], str],
    exit_code: Optional[int] = None,
) -> Optional[str]:
    """Return a Turkish 'Ortamsal (bellek)' message if logs or exit_code indicate OOM, else None."""
    pattern = _find_oom_pattern(lines, exit_code)
    if not pattern:
        return None
    return _OOM_TEMPLATE.format(pattern=pattern)


def pick_install_hint(
    lines: Union[Sequence[str], str],
    exit_code: Optional[int] = None,
) -> Optional[str]:
    """Single environmental hint for install/exit failures: disk (Fix #84) before OOM (Fix #53)."""
    return classify_disk(lines) or classify_oom(lines, exit_code)


def pick_exit_hint(
    lines: Union[Sequence[str], str],
    exit_code: Optional[int] = None,
) -> Optional[str]:
    """Select a single exit hint: disk (Fix #84) -> OOM (Fix #53) -> CLI usage (Fix #34).

    OOM (environmental memory exhaustion) must be checked before Fix #34's
    `diagnose_early_exit` so that an OOM crash whose log tail happens to
    contain usage/flag text is still reported as an environmental memory issue.
    A full disk is checked first: its write failures often surface as crashes/kills too.
    """
    env_hint = pick_install_hint(lines, exit_code)
    if env_hint:
        return env_hint
    tail = lines if isinstance(lines, str) else "\n".join(str(line) for line in lines)
    return diagnose_early_exit(tail)
