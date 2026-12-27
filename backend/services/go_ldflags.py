"""Collect `-X pkg.var=value` linker assignments from a Go repo's build files (Fix #39).

Many Go programs get their version from `go build -ldflags "-X main.version=$(VERSION)"` and
refuse to start (e.g. `logger: service version is missing`) when run via plain `go run`.
Pure function: reads build files only, never executes anything. Dynamic values become
fixed placeholders; anything outside a strict character whitelist is dropped (no injection).
"""
import re
from pathlib import Path

VERSION_PLACEHOLDER = "0.0.0-reporunner"
UNKNOWN_PLACEHOLDER = "unknown"
DATE_PLACEHOLDER = "2026-01-01T00:00:00Z"

_BUILD_FILES = ("Makefile", "GNUmakefile", "makefile", ".goreleaser.yml", ".goreleaser.yaml", "build.sh")
_MAX_BYTES = 200_000

_DYNAMIC_VALUE = r"(?:\$\([^)]*\)|\$\{[^}]*\}|\{\{[^}]*\}\}|`[^`]*`|[^\s'\"`])*"
_X_RE = re.compile(r"""-X(?:\s+|=)['"]?([A-Za-z0-9_./-]+)=(""" + _DYNAMIC_VALUE + ")")
_SYM_RE = re.compile(r"^[A-Za-z0-9_./-]+\.[A-Za-z0-9_]+$")
_SAFE_VALUE_RE = re.compile(r"^[A-Za-z0-9_.:/@+,%-]+$")
_RELEVANT_LINE_RE = re.compile(r"go\s+(?:build|install)\b|ldflags", re.IGNORECASE)


def _is_dynamic(value: str) -> bool:
    return "$" in value or "`" in value or "{{" in value


def _placeholder(sym: str) -> str:
    name = sym.rsplit(".", 1)[-1].lower()
    if "version" in name or re.search(r"(^|_)ver($|_)|ver$", name):
        return VERSION_PLACEHOLDER
    if re.search(r"commit|hash|sha|rev", name):
        return UNKNOWN_PLACEHOLDER
    if re.search(r"date|time|build", name):
        return DATE_PLACEHOLDER
    return UNKNOWN_PLACEHOLDER


def _read(path: Path) -> str:
    try:
        if not path.is_file():
            return ""
        return path.read_text(encoding="utf-8", errors="ignore")[:_MAX_BYTES]
    except OSError:
        return ""


def _candidate_files(repo_dir: Path) -> list:
    files = [repo_dir / n for n in _BUILD_FILES]
    scripts = repo_dir / "scripts"
    try:
        if scripts.is_dir():
            files += sorted(scripts.glob("*.sh"))
    except OSError:
        pass
    return files


def go_ldflags(repo_dir: Path, target: str) -> str:
    """`-X a=b -X c=d` (deduplicated, stable order) or '' when nothing usable is found.

    `target` is accepted for API symmetry; assignments to packages outside the target are
    harmless to the linker, so no filtering is done.
    """
    found: dict = {}
    for path in _candidate_files(Path(repo_dir)):
        text = _read(path)
        if not text:
            continue
        scan_all = path.name.startswith(".goreleaser")
        for line in text.splitlines():
            if "-X" not in line or not (scan_all or _RELEVANT_LINE_RE.search(line)):
                continue
            for m in _X_RE.finditer(line):
                sym, value = m.group(1), m.group(2).rstrip("\\")
                if not _SYM_RE.match(sym) or sym in found:
                    continue
                if _is_dynamic(value):
                    value = _placeholder(sym)
                elif not _SAFE_VALUE_RE.match(value):
                    continue
                found[sym] = value
    return " ".join(f"-X {sym}={val}" for sym, val in found.items())


def go_run_prefix(repo_dir: Path, target: str, vendor_flag: str = "") -> str:
    """`go run[ vendor_flag][ -ldflags "..."]` — unchanged `go run<vendor_flag>` when no ldflags found.

    Double quotes keep the local path correct (routes.py shlex-splits commands containing `"`);
    `_containerize` converts them to single quotes inside `sh -c "..."`.
    """
    flags = go_ldflags(repo_dir, target)
    base = f"go run{vendor_flag}"
    return f'{base} -ldflags "{flags}"' if flags else base
