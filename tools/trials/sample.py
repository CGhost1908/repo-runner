"""Kapsam ici olma olasiligi yuksek, sabit (dondurulmus) bir repo orneklemi uretir.

Onceki denemelerde repolar "good first issue" aramasindan rastgele geliyordu; cogu kutuphane/CLI cikti
(30 repodan 6'si kapsam ici). Burada GitHub depo aramasi web cercevesi konularina (topic) gore yapilir,
her konu icin uc yildiz araligindan (5-50, 50-500, 500-5000) aday alinir, belirli bir tohumla karistirilir
ve konular arasinda sirayla dizilir. Liste bir kez uretilir ve dosyada dondurulur; deneyler ve once/sonra
olcumleri hep ayni liste uzerinde yapilir.

Kullanim: uv run python -m tools.trials.sample --out docs/trial-runs/sample-v1.jsonl
"""
import argparse
import json
import random
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Iterable, Optional

import httpx

# (konu, beklenen ekosistem). Konu adlari GitHub topic'leridir.
TOPICS: list[tuple[str, str]] = [
    ("fastapi", "python"), ("flask", "python"), ("django", "python"), ("streamlit", "python"),
    ("gradio", "python"), ("expressjs", "node"), ("nextjs", "node"), ("nuxt", "node"),
    ("nestjs", "node"), ("vite", "node"), ("sveltekit", "node"), ("spring-boot", "java"),
    ("aspnet-core", "dotnet"), ("gin", "go"), ("go-fiber", "go"), ("echo-framework", "go"),
    ("axum", "rust"), ("actix-web", "rust"), ("rails", "ruby"), ("sinatra", "ruby"),
    ("laravel", "php"), ("hugo-site", "static"), ("jekyll-site", "static"),
]
STAR_BINS = ["5..50", "50..500", "500..5000"]
EXCLUDE_WORDS = ("awesome", "cheatsheet", "interview", "roadmap")
EXCLUDE_TOPICS = {"library", "sdk", "cli", "package", "plugin", "extension", "awesome-list"}
PER_QUERY = 30
SEARCH_PAUSE_S = 2.5  # arama API'si dakikada 30 istek
MAX_SIZE_KB = 150_000


def build_query(topic: str, stars: str, pushed_after: str) -> str:
    return (f"topic:{topic} stars:{stars} size:<{MAX_SIZE_KB} pushed:>{pushed_after} "
            "fork:false archived:false")


def keep(item: dict) -> bool:
    """Liste/kutuphane gorunumlu depolari eler; kalan her depo kapsam kontrolune girer."""
    text = f"{item.get('full_name', '')} {item.get('description') or ''}".lower()
    if any(w in text for w in EXCLUDE_WORDS):
        return False
    if EXCLUDE_TOPICS & set(item.get("topics") or []):
        return False
    return not item.get("is_template") and not item.get("disabled")


def interleave(groups: list[list[dict]]) -> list[dict]:
    """Konulari sirayla dizer: liste herhangi bir yerde kesilse de ekosistem dagilimi dengeli kalir."""
    out: list[dict] = []
    seen: set[str] = set()
    idx = 0
    while any(idx < len(g) for g in groups):
        for g in groups:
            if idx < len(g):
                name = g[idx]["full_name"].lower()
                if name not in seen:
                    seen.add(name)
                    out.append(g[idx])
        idx += 1
    return out


def _token() -> Optional[str]:
    try:
        proc = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=15,
                              stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.strip() or None


def _search(client: httpx.Client, query: str) -> list[dict]:
    for attempt in range(4):
        resp = client.get("/search/repositories", params={"q": query, "sort": "updated", "per_page": PER_QUERY})
        if resp.status_code in (403, 429):
            wait = int(resp.headers.get("retry-after") or 30 * (attempt + 1))
            print(f"[limit] {wait}s bekleniyor", file=sys.stderr)
            time.sleep(wait)
            continue
        resp.raise_for_status()
        return resp.json().get("items", [])
    return []


def row(item: dict, topic: str, eco: str, stars_bin: str) -> dict[str, Any]:
    return {
        "full_name": item["full_name"], "url": item["html_url"], "stars": item.get("stargazers_count", 0),
        "size_kb": item.get("size", 0), "language": item.get("language"), "topic": topic,
        "ecosystem": eco, "stars_bin": stars_bin, "pushed_at": item.get("pushed_at"),
    }


def collect(client: httpx.Client, topics: Iterable[tuple[str, str]], pushed_after: str,
            seed: int) -> list[dict]:
    rng = random.Random(seed)
    groups: list[list[dict]] = []
    for topic, eco in topics:
        group: list[dict] = []
        for stars in STAR_BINS:
            items = [i for i in _search(client, build_query(topic, stars, pushed_after)) if keep(i)]
            group.extend(row(i, topic, eco, stars) for i in items)
            print(f"{topic} {stars}: {len(items)}", file=sys.stderr)
            time.sleep(SEARCH_PAUSE_S)
        rng.shuffle(group)
        groups.append(group)
    return interleave(groups)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--pushed-after", default="2025-06-01")
    ap.add_argument("--seed", type=int, default=1216)
    a = ap.parse_args(argv)
    if a.out.exists():
        print(f"{a.out} zaten var; dondurulmus orneklem yeniden uretilmez.", file=sys.stderr)
        return 1
    headers = {"Accept": "application/vnd.github+json"}
    token = _token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with httpx.Client(base_url="https://api.github.com", headers=headers, timeout=30) as client:
        rows = collect(client, TOPICS, a.pushed_after, a.seed)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open("w", encoding="utf-8") as fh:
        for i, r in enumerate(rows):
            fh.write(json.dumps({"index": i, **r}, ensure_ascii=False) + "\n")
    print(f"{len(rows)} repo -> {a.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
