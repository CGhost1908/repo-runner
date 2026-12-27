"""Fix #252: Rails + PostgreSQL, ama deposunda compose yan servisi YOK ve `database.yml` sunucu adresi vermiyor.

Imza (ossf/best-practices-badge): `connection to server on socket "/var/run/postgresql/.s.PGSQL.5432" failed`.
`host:` satiri yoksa (ya da yalniz ENV ile veriliyorsa) pg istemcisi yerel unix soketine duser; konteynerde soket yok.
Kural: yan servis kurulur (Madde 7 pod'u: `sidecars.start_pod`), uygulamaya PGHOST/PGUSER/PGPASSWORD (yalniz
`database.yml` DATABASE_URL'e basvuruyorsa DATABASE_URL da) YEREL ve ATILABILIR degerlerle verilir. Deger repodan
gelmez, gercek bir anahtar degildir; pod portlari yalniz 127.0.0.1'e baglidir (Fix #48). Sunucudan once `db:prepare`
bir kez calisir: `polyglot._rails_server_db_prepare` ayni `infra_services` listesine bakar (Fix #238).
Compose zaten bir postgres/postgis yan servisi kuruyorsa bu modul devreye girmez (Fix #234-#239 yolu degismez).
"""
import re
from pathlib import Path
from typing import Optional

IMAGE = "postgres:16-alpine"
SERVICE_NAME = "postgres"
LOCAL_USER = "postgres"
LOCAL_PASSWORD = "repo_runner_local"   # atilabilir pod parolasi: yalniz 127.0.0.1'e bagli yerel konteynerde gecerli
LOCAL_DB = "app"
PORT = 5432

_ADAPTER = re.compile(r"^\s*adapter:\s*['\"]?([\w-]+)['\"]?\s*$", re.MULTILINE)
_HOST = re.compile(r"^\s*host:[ \t]*(.*?)\s*$", re.MULTILINE)
_URL = re.compile(r"^\s*url:[ \t]*(.*?)\s*$", re.MULTILINE)
_ENV_ONLY = re.compile(r"^<%=?\s*ENV(?:\[|\.fetch\()[^%]*%>$")


def _yml(repo_dir: Path) -> Optional[str]:
    f = repo_dir / "config" / "database.yml"
    if not f.is_file():
        return None
    text = f.read_text(encoding="utf-8", errors="ignore")
    return "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))  # yorum satirlari sayilmaz


def _is_rails(repo_dir: Path) -> bool:
    gemfile = repo_dir / "Gemfile"
    if (repo_dir / "bin" / "rails").exists():
        return True
    return gemfile.is_file() and re.search(r"^\s*gem\s+['\"]rails['\"]", gemfile.read_text(encoding="utf-8", errors="ignore"),
                                           re.MULTILINE) is not None


def unix_socket_postgres(repo_dir: Path) -> bool:
    """database.yml postgresql adaptoru kullaniyor ve sunucu adresi yok / yalniz ENV ile veriliyor."""
    text = _yml(repo_dir)
    if text is None or not _is_rails(repo_dir):
        return False
    if "postgresql" not in {a for a in _ADAPTER.findall(text)}:
        return False
    for value in _HOST.findall(text) + _URL.findall(text):
        if value and not _ENV_ONLY.match(value):   # sabit host/url: yan servisle eslesmesi bilinmiyor, dokunma
            return False
    return True


def service(repo_dir: Path) -> Optional[dict]:
    """`sidecars.infra_services` ile ayni bicimde yan servis; kosul yoksa None."""
    if not unix_socket_postgres(repo_dir):
        return None
    return {
        "name": SERVICE_NAME,
        "image": IMAGE,
        "env": [f"POSTGRES_PASSWORD={LOCAL_PASSWORD}"],
        "auth_defaults": [],
        "command": [],
        "ports": [PORT],
        "port_pairs": [(PORT, PORT)],
        "app_env": app_env(repo_dir),
    }


def app_env(repo_dir: Path) -> dict[str, str]:
    env = {"PGHOST": "127.0.0.1", "PGPORT": str(PORT), "PGUSER": LOCAL_USER, "PGPASSWORD": LOCAL_PASSWORD}
    text = _yml(repo_dir) or ""
    if "DATABASE_URL" in text:
        env["DATABASE_URL"] = f"postgres://{LOCAL_USER}:{LOCAL_PASSWORD}@127.0.0.1:{PORT}/{LOCAL_DB}"
    return env
