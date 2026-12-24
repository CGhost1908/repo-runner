"""Fix #579: veritabani kullanicisi, gocun actigi semayla ayni adi tasiyorsa PostgreSQL adsiz nesneleri o semaya koyar.

Kanit (aredl-backend-v2 4c206d0): `Failed to run 2026-10-08-050126_merge_aredl_arepl with: type "bounty_type" does not exist`.
`.env.example` POSTGRES_USER="aredl", bir goc `CREATE SCHEMA aredl` diyor. Varsayilan arama yolu `"$user", public` oldugundan
sonraki `CREATE TYPE bounty_type` aredl semasina dustu; son goc onu public'te ariyor. Yazarin CI'i `postgres` kullanicisiyla
kosuyor, orada sorun yok. Care: ayni (temiz) yan servise arama yolu public olarak baglanmak (libpq'nun PGOPTIONS'i).
"""
import re
from pathlib import Path
from typing import Optional

from backend.services import path_guard, sidecars
from backend.services.stack_info import REPO_SKIP_DIRS

KEY = "PGOPTIONS"
VALUE = "-c search_path=public"
MAX_SQL_FILES, MAX_SQL_BYTES = 3000, 2_000_000
_MISSING = re.compile(r'\b(type|relation) \\?"([A-Za-z_]\w*)\\?" does not exist')


def _sql_texts(repo_dir: Path):
    files = (f for f in repo_dir.rglob("*.sql") if not set(f.relative_to(repo_dir).parts) & set(REPO_SKIP_DIRS))
    for i, path in enumerate(files):
        if i >= MAX_SQL_FILES:
            return
        try:
            if path_guard.is_inside(repo_dir, path) and path.stat().st_size <= MAX_SQL_BYTES:
                yield path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue


def _database_users(repo_dir: Path) -> set[str]:
    return {e.split("=", 1)[1] for s in sidecars.infra_services(repo_dir) for e in s.get("env") or []
            if e.startswith("POSTGRES_USER=") and re.fullmatch(r"POSTGRES_USER=\w+", e)}


def plan(lines, repo_dir: Path) -> Optional[dict[str, str]]:
    """{PGOPTIONS: ...} ya da None: eksik nesne adsiz olusturulmus VE kullanici adinda sema acan goc varsa."""
    found = next((m for x in reversed([str(x) for x in lines]) if (m := _MISSING.search(x))), None)
    if found is None or not (users := _database_users(repo_dir)):
        return None
    kind = "TYPE" if found.group(1) == "type" else r"(?:TABLE|VIEW|MATERIALIZED VIEW)"
    schema = re.compile(rf'\bCREATE\s+SCHEMA\s+(?:IF\s+NOT\s+EXISTS\s+)?"?(?:{"|".join(map(re.escape, users))})"?\s*(?:;|$)', re.I | re.M)
    bare = re.compile(rf'\bCREATE\s+{kind}\s+(?:IF\s+NOT\s+EXISTS\s+)?"?{found.group(2)}"?[\s(]', re.I)
    texts = list(_sql_texts(repo_dir))
    return {KEY: VALUE} if any(schema.search(t) for t in texts) and any(bare.search(t) for t in texts) else None
