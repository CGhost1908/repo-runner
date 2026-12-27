"""Fix #612: SeaORM goc kasasi (`migration`), kapsayicidaki Rust sunucusundan once pod veritabaninda bir kez calisir.

Kanit (rim-platform/rim-server): compose'ta ayri `migrate` servisi `/app/migration up`, README `cargo run -p migration -- up`;
sunucu semayi kendisi kurmaz, bos yan servise baglanan surum tablosuz kalir. #488 yalniz Alembic/Prisma'yi bilir.
Kural: calisma alaninda `sea-orm-migration` bagimli ve `run_cli` cagiran TEK ikili kasa var, baska hicbir kaynak
`Migrator::up(` cagirmiyor (kendi goc eden sunucuya karisilmaz).
Guvenlik: DATABASE_URL'in konagi bu kosunun yan servisi degilse komut degismez; uzak veritabanina goc uygulanmaz.
"""
import re
from pathlib import Path
from typing import Optional

from backend.services.stack_info import REPO_SKIP_DIRS

_URL_HOST = re.compile(r"^(?:postgres(?:ql)?|mysql|mariadb)://(?:[^@/]*@)?(\[[^\]]+\]|[^:/?#]+)", re.IGNORECASE)
_LOCAL = frozenset({"localhost", "127.0.0.1", "[::1]"})
_NAME = re.compile(r"^\s*name\s*=\s*[\"']([\w-]+)[\"']", re.MULTILINE)
_SELF_MIGRATES = re.compile(r"\bMigrator(?:Trait)?(?:\s*as\s*\w+>)?::(?:up|fresh|refresh)\s*\(")
_RUN = "cargo run"
MAX_SOURCES, MAX_BYTES = 3000, 400_000


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore") if path.stat().st_size <= MAX_BYTES else ""
    except OSError:
        return ""


def _is_crate(folder: Path) -> bool:
    return "sea-orm-migration" in _text(folder / "Cargo.toml") and "run_cli" in _text(folder / "src" / "main.rs")


def _migrates_itself(repo_dir: Path, folder: Path, pattern: re.Pattern = _SELF_MIGRATES) -> bool:
    for i, path in enumerate(repo_dir.rglob("*.rs")):
        if i >= MAX_SOURCES:
            return True  # tamami okunamadi: karar verilmez
        parts = path.relative_to(repo_dir).parts
        if folder in path.parents or any(p in REPO_SKIP_DIRS or p in ("target", "tests") for p in parts[:-1]):
            continue
        if pattern.search(_text(path)):
            return True
    return False


def crate(repo_dir: Path) -> Optional[str]:
    """Kosulacak goc kasasinin paket adi ya da None."""
    root = _text(repo_dir / "Cargo.toml") if (repo_dir / "Cargo.toml").is_file() else ""
    if "[workspace" not in root:
        return None
    found = [m.parent for pattern in ("*/Cargo.toml", "*/*/Cargo.toml") for m in sorted(repo_dir.glob(pattern))
             if not REPO_SKIP_DIRS & set(m.relative_to(repo_dir).parts) and _is_crate(m.parent)]
    if len(found) != 1 or _migrates_itself(repo_dir, found[0]):
        return None
    name = _NAME.search(_text(found[0] / "Cargo.toml").partition("[package]")[2])
    return name.group(1) if name else None


def with_migration(cmd: list[str], repo_dir: Path, service_names: set[str]) -> list[str]:
    """`docker run ... sh -c "... cargo run"` komutunda sunucudan once goc; kosullar tutmazsa komut aynen doner."""
    if len(cmd) < 3 or cmd[-2] != "-c" or _RUN not in cmd[-1]:
        return cmd
    urls = [t.split("=", 1)[1] for prev, t in zip(cmd, cmd[1:]) if prev == "-e" and t.startswith("DATABASE_URL=")]
    host = _URL_HOST.match(urls[0]) if urls else None
    if not host or host.group(1) not in service_names | _LOCAL:
        return cmd
    name = crate(repo_dir)
    if name is None or f"-p {name} " in cmd[-1]:
        return cmd
    head, _, tail = cmd[-1].rpartition(_RUN)
    step = f"(cargo run -p {name} -- up || echo 'UYARI: sema gocu basarisiz, sunucu yine de baslatiliyor') && "
    return [*cmd[:-1], f"{head}{step}{_RUN}{tail}"]
