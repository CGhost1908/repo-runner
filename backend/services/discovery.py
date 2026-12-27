"""Good First Issues discovery via the GitHub REST API.

Searches open, unassigned issues carrying a beginner label, groups them by repository and enriches
each repository with stars, language, last push and whether Repo Runner already has a working
recipe for it. Works without a token (10 searches/min); GITHUB_TOKEN raises the limit to 30/min.
"""
import logging
import math
import os
import shutil
import subprocess
import time
from functools import lru_cache
from pathlib import Path
from typing import Optional

import httpx

from backend.services.project_meta import ProjectMetaManager
from backend.services.runnability import cached_check

GITHUB_API = "https://api.github.com"
DEFAULT_CACHE_TTL_S = 1800
CACHE_TTL_S = DEFAULT_CACHE_TTL_S  # backwards-compatible alias
MAX_REPOS = 20
BEGINNER_LABELS = ("good first issue", "good-first-issue", "beginner", "help wanted", "first-timers-only")

DEFAULT_COOLDOWN_S = 60

_cache: dict[tuple, tuple[float, list]] = {}
_cooldown_until: float = 0.0  # no GitHub calls before this timestamp (set on 403/429)


def _now() -> float:
    """Single time source so tests can monkeypatch it."""
    return time.time()


def _cache_ttl() -> int:
    """Read cache TTL in seconds from env on each call; fall back to DEFAULT_CACHE_TTL_S."""
    raw = os.environ.get("REPO_RUNNER_DISCOVER_CACHE_TTL")
    if raw is None:
        return DEFAULT_CACHE_TTL_S
    try:
        ttl = int(raw)
    except ValueError:
        return DEFAULT_CACHE_TTL_S
    return ttl if ttl >= 0 else DEFAULT_CACHE_TTL_S


class DiscoveryError(RuntimeError):
    """GitHub API failure the UI should show (rate limit, bad query)."""


class RateLimitedError(DiscoveryError):
    """GitHub rate limit (primary or secondary); retry after `retry_after` seconds."""

    def __init__(self, retry_after: int):
        self.retry_after = max(1, int(retry_after))
        super().__init__(f"GitHub hız sınırı: {self.retry_after} sn sonra tekrar dene")


def _cooldown_remaining() -> int:
    return max(0, math.ceil(_cooldown_until - _now()))


def _retry_after_seconds(res: httpx.Response) -> int:
    try:
        return max(1, math.ceil(float(res.headers["retry-after"])))
    except (KeyError, ValueError):
        pass
    try:
        return max(1, math.ceil(float(res.headers["x-ratelimit-reset"]) - _now()))
    except (KeyError, ValueError):
        return DEFAULT_COOLDOWN_S


_logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _gh_token() -> Optional[str]:
    """Run `gh auth token` once per process with a short timeout and non-interactive env."""
    if not shutil.which("gh"):
        return None
    env = os.environ.copy()
    env["GH_PROMPT_DISABLED"] = "1"
    env["GH_NO_UPDATE_NOTIFIER"] = "1"
    try:
        out = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
            stdin=subprocess.DEVNULL,
            env=env,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        _logger.warning("gh auth token failed: %s", exc)
        return None
    if out.returncode == 0 and out.stdout.strip():
        return out.stdout.strip()
    return None


def _reset_token_cache() -> None:
    """Clear cached `gh auth token` result (used by tests)."""
    _gh_token.cache_clear()


def _token() -> Optional[str]:
    """GITHUB_TOKEN, else the local GitHub CLI login (desktop app: the user's own machine)."""
    if os.environ.get("GITHUB_TOKEN"):
        return os.environ["GITHUB_TOKEN"]
    return _gh_token()


def _headers() -> dict:
    h = {"Accept": "application/vnd.github+json", "User-Agent": "repo-runner"}
    token = _token()
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def build_query(label: str, language: Optional[str], text: Optional[str]) -> str:
    if label not in BEGINNER_LABELS:
        raise DiscoveryError(f"Unsupported label: {label}")
    parts = [f'label:"{label}"', "state:open", "is:issue", "no:assignee", "archived:false"]
    if language:
        parts.append(f"language:{language.strip().split()[0]}")
    if text:
        parts.append(text.strip()[:100])
    return " ".join(parts)


def _error_message(res: httpx.Response) -> str:
    try:
        body = res.json()
        if isinstance(body, dict):
            return str(body.get("message") or "")
    except Exception:
        pass
    return ""


def _is_rate_limit(res: httpx.Response, message: str) -> bool:
    if res.status_code == 429:
        return True
    if res.status_code != 403:
        return False
    headers = {k.lower(): v for k, v in res.headers.items()}
    return (
        str(headers.get("x-ratelimit-remaining", "")).strip() == "0"
        or "retry-after" in headers
        or "rate limit" in message.lower()
    )


def _get(client: httpx.Client, path: str, params: Optional[dict] = None) -> dict:
    res = client.get(f"{GITHUB_API}{path}", params=params, headers=_headers())
    if res.status_code >= 400:
        msg = _error_message(res)
        if _is_rate_limit(res, msg):
            global _cooldown_until
            wait = _retry_after_seconds(res)
            _cooldown_until = _now() + wait
            raise RateLimitedError(wait)
        raise DiscoveryError(f"GitHub API {res.status_code}: {msg[:200]}")
    return res.json()


def _group_by_repo(items: list[dict]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for it in items:
        full_name = it["repository_url"].split("/repos/", 1)[1]
        grouped.setdefault(full_name, []).append({
            "number": it["number"],
            "title": it["title"],
            "url": it["html_url"],
            "comments": it.get("comments", 0),
            "created_at": it.get("created_at"),
            "labels": [lb["name"] for lb in it.get("labels", [])],
        })
    return grouped


SEARCH_QUERY_MAX = 256


def _repo_infos(client: httpx.Client, names: list[str]) -> dict[str, dict]:
    """Repo metadata in a few batched searches (`repo:a/b repo:c/d`) instead of one call per repo."""
    out: dict[str, dict] = {}
    batch: list[str] = []
    for name in names + [None]:
        candidate = batch + [f"repo:{name}"] if name else batch
        if name and len(" ".join(candidate)) <= SEARCH_QUERY_MAX:
            batch = candidate
            continue
        if batch:
            data = _get(client, "/search/repositories", {"q": " ".join(batch), "per_page": 100})
            out.update({r["full_name"].lower(): r for r in data.get("items", [])})
        batch = [f"repo:{name}"] if name else []
    return out


def _with_checks(workspace_dir: Path, repos: list[dict]) -> list[dict]:
    """Kurulabilirlik sonucu liste onbelleginden bagimsiz, her istekte diskten okunur."""
    return [{**r, "check": cached_check(workspace_dir, r["url"], r.get("pushed_at")) if r.get("url") else None}
            for r in repos]


def search_good_first_issues(
    workspace_dir: Path, label: str = "good first issue", language: Optional[str] = None,
    text: Optional[str] = None, page: int = 1,
) -> list[dict]:
    """Repositories with beginner issues, most-starred first."""
    return _with_checks(workspace_dir, _search_cached(workspace_dir, label, language, text, page))


def _search_cached(workspace_dir: Path, label: str, language: Optional[str], text: Optional[str],
                   page: int) -> list[dict]:
    query = build_query(label, language, text)
    key = (query, page)
    hit = _cache.get(key)
    if hit and _now() - hit[0] < _cache_ttl():
        return hit[1]
    # Cooling down after a rate limit: no GitHub call; serve stale cache if any, else fail fast.
    remaining = _cooldown_remaining()
    if remaining:
        if hit:
            return hit[1]
        raise RateLimitedError(remaining)

    try:
        repos = _fetch_repos(workspace_dir, query, page)
    except RateLimitedError:
        if hit:
            return hit[1]
        raise
    _cache[key] = (_now(), repos)
    return repos


def _fetch_repos(workspace_dir: Path, query: str, page: int) -> list[dict]:
    with httpx.Client(timeout=20) as client:
        data = _get(client, "/search/issues", {"q": query, "sort": "updated", "per_page": 100, "page": page})
        grouped = _group_by_repo(data.get("items", []))
        names = list(grouped)[:MAX_REPOS]
        infos = _repo_infos(client, names)
        repos = []
        for full_name in names:
            info = infos.get(full_name.lower())
            if not info:
                continue
            issues = grouped[full_name]
            url = info["html_url"]
            repos.append({
                "full_name": full_name,
                "url": url,
                "description": info.get("description") or "",
                "stars": info.get("stargazers_count", 0),
                "language": info.get("language"),
                "pushed_at": info.get("pushed_at"),
                "has_recipe": ProjectMetaManager.find_cached_recipe(url, workspace_dir) is not None,
                "size_kb": info.get("size", 0),
                "issues": issues,
            })
    repos.sort(key=lambda r: (r["has_recipe"], r["stars"]), reverse=True)
    return repos
