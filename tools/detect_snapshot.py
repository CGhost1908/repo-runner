"""Read-only detection snapshot over existing local clones (regression scan).

Walks the given roots, runs ``StackDetector().analyze(repo, port=8000)`` on every
sub-folder that contains ``.git`` and writes one JSON file. No network, no clone,
no install, no Docker; incomplete clones (Fix #101 marker) are recorded as skipped.

Usage: uv run python tools/detect_snapshot.py [ROOT ...] [--out FILE] [--timeout 60]
Default roots: ~/.repo-runner/workspaces and %TEMP%/rr_trial/discover_*.
"""
import argparse
import json
import os
import re
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.services.detector import StackDetector
from backend.services.repo_manager import INCOMPLETE_CLONE_MARKER

DETECT_TIMEOUT_S = 60
RUN_COMMAND_MAX = 160
STATUS_OK = "ok"
STATUS_ERROR = "hata"
STATUS_TIMEOUT = "zaman aşımı"
STATUS_SKIPPED = "atlandı"
RECORD_FIELDS = (
    "repo", "root", "framework", "is_standard", "run_command", "install_command",
    "services_count", "fix_notes", "uses_ollama", "ai_requirements", "süre_sn", "durum", "hata",
)
_USERS_PATH_RE = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s\"']+", re.IGNORECASE)


def _emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def _default_roots() -> list[Path]:
    roots = [Path.home() / ".repo-runner" / "workspaces"]
    trial = Path(tempfile.gettempdir()) / "rr_trial"
    if trial.is_dir():
        roots.extend(sorted(p for p in trial.glob("discover_*") if p.is_dir()))
    return roots


def _iter_repos(root: Path) -> list[Path]:
    if (root / ".git").exists():
        return [root]
    if not root.is_dir():
        return []
    return sorted((p for p in root.iterdir() if p.is_dir() and (p / ".git").exists()),
                  key=lambda p: p.name.lower())


def _empty_record(repo_dir: Path, root_label: str) -> dict[str, Any]:
    rec: dict[str, Any] = {k: None for k in RECORD_FIELDS}
    rec.update(repo=repo_dir.name, root=root_label, fix_notes=[], services_count=0)
    return rec


def _analyze_with_timeout(repo_dir: Path, timeout_s: float) -> tuple[Any, Optional[str], Optional[str]]:
    """Return (info, status, error) running analyze in a daemon thread bounded by join(timeout)."""
    box: dict[str, Any] = {}

    def _worker() -> None:
        try:
            box["info"] = StackDetector().analyze(repo_dir, port=8000)
        except BaseException as exc:  # noqa: BLE001
            box["exc"] = exc

    th = threading.Thread(target=_worker, daemon=True, name=f"detect-{repo_dir.name}")
    th.start()
    th.join(timeout=timeout_s)
    if th.is_alive():
        return None, STATUS_TIMEOUT, f"detect timeout ({int(timeout_s)}s)"
    if "exc" in box:
        exc = box["exc"]
        return None, STATUS_ERROR, f"{type(exc).__name__}: {exc}"[:300]
    return box.get("info"), STATUS_OK, None


def snapshot_repo(repo_dir: Path, root_label: str, timeout_s: float = DETECT_TIMEOUT_S) -> dict[str, Any]:
    rec = _empty_record(repo_dir, root_label)
    if (repo_dir / INCOMPLETE_CLONE_MARKER).exists():
        rec.update(durum=STATUS_SKIPPED, hata=f"yarım klon ({INCOMPLETE_CLONE_MARKER})", **{"süre_sn": 0.0})
        return rec
    t0 = time.monotonic()
    try:
        info, status, err = _analyze_with_timeout(repo_dir, timeout_s)
        if info is not None:
            run_cmd = info.run_command
            rec.update(
                framework=info.framework,
                is_standard=info.is_standard,
                run_command=run_cmd[:RUN_COMMAND_MAX] if isinstance(run_cmd, str) else run_cmd,
                install_command=info.install_command,
                services_count=len(info.services or []),
                fix_notes=[str(f) for f in (info.detected_files or []) if "Fix #" in str(f)],
                uses_ollama=getattr(info, "uses_ollama", None),
                ai_requirements=getattr(info, "ai_requirements", None),
            )
        rec.update(durum=status, hata=err)
    except Exception as exc:  # noqa: BLE001 — one bad repo must not stop the scan
        rec.update(durum=STATUS_ERROR, hata=f"{type(exc).__name__}: {exc}"[:300])
    rec["süre_sn"] = round(time.monotonic() - t0, 2)
    return rec


def _path_variants(paths: list[Path]) -> list[str]:
    out: set[str] = set()
    for p in paths:
        for s in (str(p), str(p.resolve()) if p.exists() else str(p)):
            if len(s) > 3:
                out.update({s, s.replace("\\", "/"), s.replace("/", "\\")})
    return sorted(out, key=len, reverse=True)


def _scrub(value: Any, secrets: list[str]) -> Any:
    if isinstance(value, str):
        for s in secrets:
            value = re.sub(re.escape(s), "<path>", value, flags=re.IGNORECASE)
        return _USERS_PATH_RE.sub("<home>", value)
    if isinstance(value, dict):
        return {k: _scrub(v, secrets) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(v, secrets) for v in value]
    return value


def sanitize_payload(payload: dict[str, Any], roots: list[Path]) -> str:
    """Scrub home/root absolute paths and assert none remain; returns JSON text."""
    home = Path.home()
    sensitive = [home, *roots]
    if os.environ.get("USERPROFILE"):
        sensitive.append(Path(os.environ["USERPROFILE"]))
    variants = _path_variants(sensitive)
    clean = _scrub(payload, variants)
    text = json.dumps(clean, ensure_ascii=False, indent=2, default=str)
    low = text.lower()
    for v in variants:
        assert v.lower() not in low and json.dumps(v)[1:-1].lower() not in low, "absolute path leaked"
    assert not _USERS_PATH_RE.search(text.replace("\\\\", "\\")), "home path leaked"
    return text


def run_snapshot(roots: list[Path], out: Path, timeout_s: float = DETECT_TIMEOUT_S,
                 echo: bool = True) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    t0 = time.monotonic()
    for root in roots:
        for repo_dir in _iter_repos(root):
            rec = snapshot_repo(repo_dir, root.name, timeout_s)
            records.append(rec)
            if echo:
                _emit({k: rec[k] for k in ("root", "repo", "framework", "durum", "süre_sn")})
    counts = {s: sum(1 for r in records if r["durum"] == s)
              for s in (STATUS_OK, STATUS_ERROR, STATUS_TIMEOUT, STATUS_SKIPPED)}
    payload = {
        "olusturma": datetime.now().isoformat(timespec="seconds"),
        "kokler": [r.name for r in roots],
        "ozet": {"toplam": len(records), **counts, "toplam_sn": round(time.monotonic() - t0, 2)},
        "depolar": records,
    }
    text = sanitize_payload(payload, roots)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return json.loads(text)


def _parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Read-only StackDetector snapshot over local clones.")
    ap.add_argument("roots", nargs="*", type=Path, help="root folders (default: workspaces + rr_trial/discover_*)")
    ap.add_argument("--out", type=Path, default=None,
                    help="output JSON (default: %%TEMP%%/rr_trial/detect_snapshot_<YYYYmmdd_HHMMSS>.json)")
    ap.add_argument("--timeout", type=float, default=DETECT_TIMEOUT_S, help="per-repo detect limit (s)")
    return ap.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    args = _parse_args(argv)
    roots = list(args.roots) or _default_roots()
    out = args.out or (Path(tempfile.gettempdir()) / "rr_trial"
                       / f"detect_snapshot_{datetime.now():%Y%m%d_%H%M%S}.json")
    data = run_snapshot(roots, out, timeout_s=max(1.0, args.timeout))
    _emit({"ozet": data["ozet"], "out": out.name})
    return 0


if __name__ == "__main__":
    sys.exit(main())
