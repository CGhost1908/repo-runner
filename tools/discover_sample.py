"""Discover a sample of repos with good-first-issues, shallow-clone and detect only.

Usage: uv run python tools/discover_sample.py [--language rust] [--max-repos 5]
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config import get_settings
from backend.services.detector import StackDetector
from backend.services.discovery import DiscoveryError, RateLimitedError, search_good_first_issues
from backend.services.polyglot import analyze_polyglot
from backend.services.repo_manager import (
    INCOMPLETE_CLONE_MARKER,
    _disk_error_detail,
    classify_disk_error,
)

MAX_REPOS = 5
CLONE_TIMEOUT_S = 120
DETECT_TIMEOUT_S = 60
OVERALL_CAP_S = 600
SCOPE_CLASSES = {"library", "cli", "gae_platform", "browser_extension", "desktop", "unknown"}


def _emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def _fresh_clone_dir(base_dir: Path, slug: str) -> Path:
    candidate = base_dir / slug
    if not candidate.exists():
        return candidate
    idx = 2
    while (base_dir / f"{slug}_{idx}").exists():
        idx += 1
    return base_dir / f"{slug}_{idx}"


def _write_incomplete_marker(dest: Path, note: str) -> None:
    """Record an incomplete-clone marker inside dest when dest already exists."""
    if not dest.is_dir():
        return
    try:
        (dest / INCOMPLETE_CLONE_MARKER).write_text(note[:200] + "\n", encoding="utf-8")
    except OSError:
        pass


def _clone_repo(url: str, dest: Path, timeout_s: float) -> Optional[str]:
    marker = dest / INCOMPLETE_CLONE_MARKER
    if marker.exists():
        return f"yarım klon ({INCOMPLETE_CLONE_MARKER})"
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    try:
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", url, str(dest)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        msg = f"git clone timeout ({int(timeout_s)}s)"
        _write_incomplete_marker(dest, msg)
        return msg
    except OSError as exc:
        msg = f"git clone os error: {exc}"
        _write_incomplete_marker(dest, msg)
        return msg
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = err[-1][:200] if err else f"exit {proc.returncode}"
        _write_incomplete_marker(dest, f"returncode={proc.returncode}: {tail}")
        # Fix #83: separate disk-full from network/limit environmental failures
        if classify_disk_error(proc.stderr or proc.stdout or ""):
            return f"ortamsal (disk): {_disk_error_detail(proc.stderr or proc.stdout or '')}"
        return f"git clone failed: {tail}"
    if marker.exists():
        try:
            marker.unlink()
        except OSError:
            pass
    return None


def _run_detect_with_timeout(
    repo_dir: Path, timeout_s: float, language: str = "rust"
) -> tuple[Any, Any, Optional[str]]:
    result: dict[str, Any] = {}
    exc_box: list[BaseException] = []

    def _worker() -> None:
        try:
            info = StackDetector().analyze(repo_dir, port=8000)
            poly = None
            if (info.framework or "") not in (language, f"{language}_docker"):
                poly = analyze_polyglot(repo_dir, 8000, [], [])
            result["info"] = info
            result["poly"] = poly
        except BaseException as exc:  # noqa: BLE001
            exc_box.append(exc)

    th = threading.Thread(target=_worker, daemon=True)
    th.start()
    th.join(timeout=timeout_s)
    if th.is_alive():
        return None, None, f"detect timeout ({int(timeout_s)}s)"
    if exc_box:
        return None, None, f"detect error: {exc_box[0]}"
    return result.get("info"), result.get("poly"), None


def _parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Discover a sample of repos with good-first-issues, shallow-clone and detect only."
    )
    parser.add_argument(
        "--language",
        default="rust",
        help="GitHub language filter (default: rust)",
    )
    parser.add_argument(
        "--max-repos",
        type=int,
        default=MAX_REPOS,
        help=f"Maximum number of repos to sample (default: {MAX_REPOS})",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    args = _parse_args(argv)
    language = (args.language or "rust").strip().lower() or "rust"
    max_repos = max(1, args.max_repos)
    t_start = time.monotonic()

    try:
        settings = get_settings()
        raw_repos = search_good_first_issues(
            settings.workspace_dir,
            label="good first issue",
            language=language,
            text=None,
            page=1,
        )
    except (RateLimitedError, DiscoveryError, httpx.HTTPError) as exc:
        _emit({"error": "ortamsal (ağ/limit)", "detail": str(exc)[:300]})
        return 0

    repos: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_repos:
        full_name = item.get("full_name") or ""
        key = full_name.lower()
        if not full_name or key in seen:
            continue
        seen.add(key)
        repos.append(item)
        if len(repos) >= max_repos:
            break

    base_dir = Path(tempfile.gettempdir()) / "rr_trial" / f"discover_{language}"
    base_dir.mkdir(parents=True, exist_ok=True)

    for item in repos:
        remaining = OVERALL_CAP_S - (time.monotonic() - t_start)
        if remaining <= 0:
            _emit({"aborted": "overall_cap"})
            return 0

        repo_t0 = time.monotonic()
        full_name = item["full_name"]
        slug = full_name.replace("/", "__")
        dest = _fresh_clone_dir(base_dir, slug)
        url = item.get("url") or f"https://github.com/{full_name}"
        stars = item.get("stars", 0)
        issue_count = len(item.get("issues") or [])

        clone_err = _clone_repo(url, dest, timeout_s=min(CLONE_TIMEOUT_S, max(1.0, remaining)))
        if clone_err:
            _emit({
                "repo": full_name,
                "stars": stars,
                "issue_count": issue_count,
                "framework": None,
                "run_command": None,
                "install_command": None,
                "scope_class": None,
                "detected_files": [],
                "notes": None,
                "duration_s": round(time.monotonic() - repo_t0, 2),
                "error": clone_err,
            })
            if time.monotonic() - t_start >= OVERALL_CAP_S:
                _emit({"aborted": "overall_cap"})
                return 0
            continue

        remaining = OVERALL_CAP_S - (time.monotonic() - t_start)
        if remaining <= 0:
            _emit({"aborted": "overall_cap"})
            return 0

        info, poly, det_err = _run_detect_with_timeout(
            dest,
            timeout_s=min(DETECT_TIMEOUT_S, max(1.0, remaining)),
            language=language,
        )
        if det_err or info is None:
            _emit({
                "repo": full_name,
                "stars": stars,
                "issue_count": issue_count,
                "framework": None,
                "run_command": None,
                "install_command": None,
                "scope_class": None,
                "detected_files": [],
                "notes": None,
                "duration_s": round(time.monotonic() - repo_t0, 2),
                "error": det_err or "detect returned None",
            })
        else:
            detected_files = [str(x)[:120] for x in (info.detected_files or [])[:6]]
            notes: list[str] = []
            if poly is not None and poly.framework != info.framework:
                notes.append(f"polyglot={poly.framework}")
            scope_class = info.framework if info.framework in SCOPE_CLASSES else None
            _emit({
                "repo": full_name,
                "stars": stars,
                "issue_count": issue_count,
                "framework": info.framework,
                "run_command": info.run_command,
                "install_command": info.install_command,
                "scope_class": scope_class,
                "detected_files": detected_files,
                "notes": "; ".join(notes) if notes else None,
                "duration_s": round(time.monotonic() - repo_t0, 2),
                "error": None,
            })

        if time.monotonic() - t_start >= OVERALL_CAP_S:
            _emit({"aborted": "overall_cap"})
            return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
