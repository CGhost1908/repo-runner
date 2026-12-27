"""Fix #302: Django + PostgreSQL, ama deposunda compose yan servisi YOK ve ayarlar kendi kendine yeten yerel bir DSN tarif ediyor.

Imza (openstax/openstax-cms): `settings/base.py` `DATABASES['default']` PostgreSQL motoru, HOST `os.getenv('DATABASE_HOST',
'localhost')`, PORT 5432, USER/PASSWORD/NAME ortam degiskeni + SABIT varsayilan (`postgres` / `postgres` / `oscms_prodcms`);
log `connection to server at "localhost", port 5432 failed: Connection refused` (db_unreachable). Yan servis yalniz compose'tan
kuruldugu icin hicbir sunucu yoktu.
Kural: `manage.py` olan bir Django deposunda ayar dosyasi PostgreSQL motorunu SABIT yazmis, HOST yok/loopback, PORT 5432/yok ve
USER, PASSWORD, NAME icin kaynaktaki sabit deger ya da `os.getenv(..., 'sabit')` varsayilani varsa Madde 7 pod'una `postgres`
yan servisi eklenir; kimlik bilgileri ayarlardaki varsayilanlarin AYNISIDIR (uydurulmaz, gercek anahtar degildir), pod portu
yalniz 127.0.0.1'e baglidir (Fix #48). Bilgilerden biri kaynakta yoksa, HOST uzak bir ad ise, `DATABASE_URL`/`dj_database_url`
kullaniliyorsa ya da compose zaten postgres/postgis kuruyorsa bu modul devreye girmez: o projelerde davranis birebir ayni.
"""
import re
from pathlib import Path
from typing import Optional

IMAGE = "postgres:16-alpine"
SERVICE_NAME = "postgres"
PORT = 5432
_LOOPBACK = {"", "localhost", "127.0.0.1", "::1"}
_SKIP_DIRS = frozenset({"node_modules", ".git", ".venv", "venv", "env", "site-packages", "tests", "test", "docs", "migrations"})
_MAX_FILES = 200
_MAX_BYTES = 300_000
_MAX_DEPTH = 4

_DATABASES = re.compile(r"^DATABASES\s*=\s*\{", re.MULTILINE)
_PG_ENGINE = re.compile(r"""['"]ENGINE['"]\s*:\s*['"][\w.]*(?:postgresql|postgis|psycopg)[\w.]*['"]""")
_ENV_DEFAULT = re.compile(r"""os\.(?:getenv|environ\.get)\(\s*['"][\w]+['"]\s*(?:,\s*['"]([^'"]*)['"])?\s*\)""")
_LITERAL = re.compile(r"""^['"]([^'"]*)['"]$""")
_CONFIGURED_ELSEWHERE = re.compile(r"dj_database_url|DATABASE_URL")


def _block(text: str) -> Optional[str]:
    """`DATABASES = { ... }` govdesi (suslu parantez dengeli) ya da None."""
    m = _DATABASES.search(text)
    if not m:
        return None
    depth, i = 0, m.end() - 1
    for j in range(i, len(text)):
        depth += text[j] == "{"
        depth -= text[j] == "}"
        if depth == 0:
            return text[i:j + 1]
    return None


def _value(block: str, key: str) -> tuple[str, str]:
    """('missing'|'value'|'unknown', deger): sabit ya da `os.getenv(ad, 'sabit')` varsayilani; baska her sey 'unknown'."""
    m = re.search(rf"""['"]{key}['"]\s*:\s*(.+?)\s*(?:,\s*(?:#.*)?$|\}}\s*$)""", block, re.MULTILINE)
    if not m:
        return "missing", ""
    expr = m.group(1).strip()
    if lit := _LITERAL.match(expr):
        return "value", lit.group(1)
    if env := _ENV_DEFAULT.fullmatch(expr):
        return ("value", env.group(1)) if env.group(1) is not None else ("unknown", "")
    return "unknown", ""


def _is_django(repo_dir: Path) -> bool:
    return (repo_dir / "manage.py").is_file()


def _settings_files(repo_dir: Path):
    seen = 0
    for path in sorted(repo_dir.rglob("*.py")):
        rel = path.relative_to(repo_dir).parts
        if len(rel) > _MAX_DEPTH or _SKIP_DIRS.intersection(rel[:-1]) or path.is_symlink():
            continue
        if "settings" not in path.name and "settings" not in rel[-2:-1]:
            continue
        seen += 1
        if seen > _MAX_FILES:
            return
        try:
            if path.stat().st_size > _MAX_BYTES:
                continue
            yield path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue


def credentials(repo_dir: Path) -> Optional[dict[str, str]]:
    """{'user','password','name'} ayarlardaki sabit varsayilanlardan; kosullar saglanmiyorsa None."""
    if not _is_django(repo_dir):
        return None
    for text in _settings_files(repo_dir):
        block = _block(text)
        if not block or not _PG_ENGINE.search(block):
            continue
        if _CONFIGURED_ELSEWHERE.search(text):
            return None
        host_kind, host = _value(block, "HOST")
        port_kind, port = _value(block, "PORT")
        if host_kind == "unknown" or (host_kind == "value" and host not in _LOOPBACK):
            return None
        if port_kind == "unknown" or (port_kind == "value" and port not in ("", str(PORT))):
            return None
        out = {}
        for field, key in (("user", "USER"), ("password", "PASSWORD"), ("name", "NAME")):
            kind, val = _value(block, key)
            if kind != "value" or not val:
                return None
            out[field] = val
        return out
    return None


def service(repo_dir: Path) -> Optional[dict]:
    """`sidecars.infra_services` ile ayni bicimde yan servis; kosul yoksa None."""
    cred = credentials(repo_dir)
    if not cred:
        return None
    return {
        "name": SERVICE_NAME,
        "image": IMAGE,
        "env": [f"POSTGRES_USER={cred['user']}", f"POSTGRES_PASSWORD={cred['password']}", f"POSTGRES_DB={cred['name']}"],
        "auth_defaults": [],
        "command": [],
        "ports": [PORT],
        "port_pairs": [(PORT, PORT)],
    }
