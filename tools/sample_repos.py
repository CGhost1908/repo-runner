"""Draw an unbiased random sample of public GitHub repos for the success-rate experiment.

Population: non-fork, non-archived repos with >= MIN_STARS stars and < 100 MB, created 2015-2025.
Method: pick a uniformly random creation day, query the GitHub search API for that day, pick one
result uniformly at random. Seeded, so the sample is reproducible.

Usage: python tools/sample_repos.py --n 30 --seed 42 > .trials/sample.txt
"""
import argparse
import datetime as dt
import json
import random
import subprocess
import sys

MIN_STARS = 20
START, END = dt.date(2015, 1, 1), dt.date(2025, 12, 31)


def search_day(day: dt.date) -> list[dict]:
    q = f"created:{day.isoformat()} stars:>={MIN_STARS} fork:false archived:false size:<100000"
    out = subprocess.run(
        ["gh", "api", "-X", "GET", "search/repositories", "-f", f"q={q}", "-f", "per_page=100"],
        capture_output=True, text=True, encoding="utf-8", check=False,
    )
    if out.returncode != 0:
        print(f"# search failed for {day}: {out.stderr.strip()[:120]}", file=sys.stderr)
        return []
    return json.loads(out.stdout).get("items", [])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    rng = random.Random(args.seed)
    span = (END - START).days
    picked: list[str] = []
    while len(picked) < args.n:
        items = search_day(START + dt.timedelta(days=rng.randrange(span + 1)))
        if not items:
            continue
        repo = rng.choice(items)
        if repo["full_name"] not in picked:
            picked.append(repo["full_name"])
            print(f"{repo['full_name']}\t{repo.get('language') or '-'}\t{repo['stargazers_count']}", flush=True)


if __name__ == "__main__":
    main()
