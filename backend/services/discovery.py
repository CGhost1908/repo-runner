"""Good First Issues discovery via the GitHub REST API.

Searches open, unassigned issues carrying a beginner label, groups them by repository and enriches
each repository with stars, language, last push and whether Repo Runner already has a working
recipe for it. Works without a token (10 searches/min); GITHUB_TOKEN raises the limit to 30/min.
"""
import os
import shutil
import subprocess
import time
from functools import lru_cache
from pathlib import Path
from typing import Optional

import httpx

from backend.services.project_meta import ProjectMetaManager

GITHUB_API = "https://api.github.com"
CACHE_TTL_S = 600
MAX_REPOS = 20
BEGINNER_LABELS = ("good first issue", "good-first-issue", "beginner", "help wanted", "first-timers-only")

_cache: dict[tuple, tuple[float, list]] = {}


class DiscoveryError(RuntimeError):
    """GitHub API failure the UI should show (rate limit, bad query)."""


@lru_cache(maxsize=1)
def _token() -> Optional[str]:
    """GITHUB_TOKEN, else the local GitHub CLI login (desktop app: the user's own machine)."""
    if os.environ.get("GITHUB_TOKEN"):
        return os.environ["GITHUB_TOKEN"]
    if shutil.which("gh"):
        out = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=False)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    return None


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


def _get(client: httpx.Client, path: str, params: Optional[dict] = None) -> dict:
    res = client.get(f"{GITHUB_API}{path}", params=params, headers=_headers())
    if res.status_code == 403 and res.headers.get("x-ratelimit-remaining") == "0":
        raise DiscoveryError("GitHub API rate limit reached; set GITHUB_TOKEN or wait a minute.")
    if res.status_code >= 400:
        raise DiscoveryError(f"GitHub API {res.status_code}: {res.json().get('message', '')[:200]}")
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


def search_good_first_issues(
    workspace_dir: Path, label: str = "good first issue", language: Optional[str] = None,
    text: Optional[str] = None, page: int = 1,
) -> list[dict]:
    """Repositories with beginner issues, most-starred first."""
    query = build_query(label, language, text)
    key = (query, page)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL_S:
        return hit[1]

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
                "issues": issues,
            })
    repos.sort(key=lambda r: (r["has_recipe"], r["stars"]), reverse=True)
    _cache[key] = (time.time(), repos)
    return repos
