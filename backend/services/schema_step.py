"""Fix #488: depodaki sema gocu, atilabilir yan servis veritabaninda sunucudan once bir kez calistirilir.

Imza: vulnwatch/sentinel (Makefile `migrate: uv run alembic upgrade head`; postgres yan servisi hazir, uygulama acilista
`relation "system_setting" does not exist` ile cikiyor) ve palavido-dev/gratis-gis (README `db:migrate`, 206 Prisma gocu). Bos
yan servise sema kuran bir adim yalniz Django/Rails/Laravel icin vardi.
Kural: (a) bu kosunun pod'u calisiyor VE ortamdaki/`.env`deki TUM veritabani adresleri yerel (loopback); (b) Alembic:
`alembic.ini` + en az bir surum dosyasi + deponun belge/derleme dosyalarinda `alembic upgrade`; Prisma: tek aday paket,
`migrations/*/migration.sql` var, calistirma betigi gocu zaten yapmiyor. Komutlar `alembic upgrade head` ve
`prisma migrate deploy` (yalniz commit'li gocleri uygular; veri silmez, soru sormaz).
Guvenlik: adresin portu docker'in pod icin bildirdigi porta cevrilir. Pod o portu yayimlamiyorsa adim atlanir; boylece
kullanicinin kendi yerel ya da uzak veritabanina hicbir zaman goc uygulanmaz. Basarisizlik yalniz uyari yazar.
"""
import re
from pathlib import Path
from typing import NamedTuple, Optional

from backend.services import node_prisma

_URL = re.compile(r"^(?P<head>(?P<scheme>postgres(?:ql)?|mysql|mariadb)(?:\+\w+)?://(?:[^@/]*@)?)(?P<host>\[[^\]]+\]|[^:/?#]*)"
                  r"(?::(?P<port>\d+))?(?P<rest>[/?#].*)?$", re.I)
_DEFAULT = {"postgres": 5432, "postgresql": 5432, "mysql": 3306, "mariadb": 3306}
_LOCAL = frozenset({"localhost", "127.0.0.1", "[::1]"})
_ALEMBIC = re.compile(r"\balembic\s+(?:-\S+\s+\S+\s+)*upgrade\b")
_PY_SERVER = re.compile(r"^\s*(?:\w+=\S*\s+)*(?:uvicorn|gunicorn|hypercorn|granian|fastapi|flask|python3?|py)\b")
_DOCS = ("README.md", "README.rst", "readme.md", "Makefile", "makefile", "justfile", "Justfile", "Taskfile.yml", "Dockerfile",
         "Procfile", "pyproject.toml", "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")
_PM = re.compile(r"(?:^|[\s&;])(pnpm|yarn|npm)\b")
_PRISMA_DONE = re.compile(r"migrate\s+(?:deploy|dev)|db\s+push")
_SAFE_NAME = re.compile(r"(?:@[\w.-]+/)?[\w.-]+")
MAX_BYTES = 400_000


class Step(NamedTuple):
    command: str
    python: bool


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore") if path.is_file() and path.stat().st_size <= MAX_BYTES else ""
    except OSError:
        return ""


def _alembic(run_command: str, repo_dir: Path, svc_dir: Path) -> Optional[Step]:
    ini = _text(svc_dir / "alembic.ini")
    if not ini or not _PY_SERVER.match(run_command) or _ALEMBIC.search(run_command):
        return None
    where = re.search(r"^\s*script_location\s*=\s*(\S+)", ini, re.M)
    folder = svc_dir / (where.group(1).replace("%(here)s/", "").replace("%(here)s", ".") if where else "alembic")
    if (svc_dir / "alembic" / "__init__.py").is_file():  # `python -m alembic` depodaki paketi acardi
        return None
    if not any((folder / "versions").glob("*.py")):
        return None
    docs = [d / n for d in dict.fromkeys((repo_dir, svc_dir)) for n in _DOCS]
    docs += [f for d in dict.fromkeys((repo_dir, svc_dir)) for sub in ("", "scripts", "docker") for f in sorted((d / sub).glob("*.sh"))]
    return Step("python -m alembic upgrade head", True) if any(_ALEMBIC.search(_text(f)) for f in docs) else None


def _prisma(run_command: str, svc_dir: Path) -> Optional[Step]:
    pm = _PM.search(run_command)
    if not pm or not (svc_dir / "package.json").is_file():
        return None
    cand = node_prisma.prisma_candidate(svc_dir)
    if cand is None:
        return None
    folder, name = cand
    if name is not None and not _SAFE_NAME.fullmatch(name):
        return None
    migrations = [d / "migrations" for d in (folder / "prisma", folder) if (d / "migrations").is_dir()]
    if not migrations or not any(migrations[0].glob("*/migration.sql")):
        return None
    scripts = [node_prisma._pkg_data(d).get("scripts") for d in dict.fromkeys((svc_dir, folder))]
    used = [str(s.get(k)) for s in scripts if isinstance(s, dict) for k in node_prisma._LIFECYCLE if s.get(k)]
    if any(_PRISMA_DONE.search(s) for s in [run_command, *used]):
        return None
    return Step(node_prisma.generate_command(pm.group(1), name).replace("prisma generate", "prisma migrate deploy"), False)


def plan(run_command: Optional[str], repo_dir: Path, svc_dir: Path) -> Optional[Step]:
    run = run_command or ""
    if re.match(r"\s*docker\b", run):
        return None
    return _alembic(run, repo_dir, svc_dir) or _prisma(run, svc_dir)


def pinned_env(declared: dict[str, str], published: dict[int, int]) -> Optional[dict[str, str]]:
    """Veritabani adresleri pod'un GERCEK ana makine portuna baglanmis ortam; adres yoksa, biri uzaksa ya da pod o portu
    yayimlamiyorsa None. `published`: kapsayici portu -> ana makine portu."""
    out: dict[str, str] = {}
    for key, val in declared.items():
        m = _URL.match(str(val).strip().strip("\"'"))
        if m is None:
            continue
        port = published.get(_DEFAULT[m.group("scheme").lower()])
        if m.group("host").lower() not in _LOCAL or port is None:
            return None
        out[key] = f"{m.group('head')}127.0.0.1:{port}{m.group('rest') or ''}"
    return out or None
