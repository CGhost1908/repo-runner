"""Shared environmental (disk-full) classifier for clone, install and process-exit logs (Fix #83, Fix #84)."""

from typing import Optional, Sequence, Union

# Fix #83: clone stderr markers (repo_manager.classify_disk_error); unchanged set
DISK_MARKERS = ("no space left on device", "enospc", "there is not enough space on the disk", "disk full")

# Fix #84: pipeline log markers - only exact OS/tool disk-full texts; plain 'disk'/'space' never match
PIPELINE_DISK_MARKERS = (
    "no space left on device",
    "enospc",
    "there is not enough space on the disk",
    "errno 28",
)

DISK_HINT = (
    "Ortamsal (disk): disk alanı yetersiz (No space left on device); "
    "çalışma klasörünün / Docker veri klasörünün bulunduğu sürücüde yer açıp tekrar deneyin."
)

_TAIL_LINES = 40


def classify_disk(log_lines: Union[Sequence[str], str]) -> Optional[str]:
    """Return the Turkish 'Ortamsal (disk)' hint if the last 40 log lines show a full disk, else None."""
    lines = log_lines.splitlines() if isinstance(log_lines, str) else [str(ln) for ln in log_lines]
    low = "\n".join(lines[-_TAIL_LINES:]).lower()
    if any(m in low for m in PIPELINE_DISK_MARKERS):
        return DISK_HINT
    return None
