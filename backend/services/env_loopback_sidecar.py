"""Fix #363: compose'suz depo `.env` (ya da #361 sablonu) icinde YEREL loopback PostgreSQL/Redis bildiriyor -> atilabilir yan servis.

Imza: Nerimity/nerimity-server (`template.env`: DATABASE_URL="postgresql://postgres:123@localhost/postgres", REDIS_HOST="localhost",
REDIS_PORT=6379). Depoda compose yok, yan servisler yalniz compose'tan kuruldugu icin uygulama bos bir localhost'a baglaniyordu.
Kural (hepsi birden): kok dizinde compose dosyasi yok (dev_compose da bulamiyor) VE `.env` (yoksa .env.example/.sample/.template/
template.env ...) `postgres(ql)://` DATABASE_URL'i ya da REDIS_URL / REDIS_HOST'u bildiriyor VE o turdeki TUM bildirimlerin sunucusu
`localhost` / `127.0.0.1` (uzak/dis sunucu bir tane bile varsa o tur kurulmaz, dosyaya dokunulmaz).
Davranis: resmi `postgres:16-alpine` / `redis:7-alpine` Madde 7 pod'una eklenir; kullanici/parola/veritabani `.env`'deki yerel degerlerle
verilir (parola yoksa yalniz yerel pod icin `trust`; deger guvenli degilse uydurulmaz). Parola gunluge yazilmaz. Port yalniz
127.0.0.1'e yayimlanir; ana makine portu tasinirsa `sidecars.implicit_port_env` portsuz adresleri yeni porta baglar.
Compose'lu projeler ve Rails/Django/Rack/Mongo yollari degismez: bu modul onlardan sonra ve yalniz o tur yan servis yokken calisir.
"""
import re
from pathlib import Path
from typing import Optional

PG_IMAGE, REDIS_IMAGE = "postgres:16-alpine", "redis:7-alpine"
PG_PORT, REDIS_PORT = 5432, 6379
_ENV_FILES = (".env", ".env.example", ".env.sample", ".env.template", "template.env", "example.env", "sample.env")
_PG_KEYS = ("DATABASE_URL", "DATABASE_DIRECT_URL", "DIRECT_URL", "POSTGRES_URL", "POSTGRES_PRISMA_URL")
_LOCAL = frozenset({"localhost", "127.0.0.1", "[::1]"})
_USER, _NAME = re.compile(r"[A-Za-z_][\w.-]{0,31}"), re.compile(r"\w{1,64}")
_PASS = re.compile(r"[A-Za-z0-9_.-]{1,24}")
_URL = re.compile(r"^(?P<scheme>[A-Za-z][\w+.-]*)://(?:(?P<user>[^:@/]*)(?::(?P<pw>[^@/]*))?@)?"
                  r"(?P<host>\[[^\]]+\]|[^:/?#@]*)(?::(?P<port>\d+))?(?P<rest>[/?#].*)?$")


def _dotenv(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        m = re.match(r"\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*?)\s*$", line)
        if m:
            out[m.group(1)] = m.group(2).strip().strip("'\"")
    return out


def env_values(repo_dir: Path) -> dict[str, str]:
    """`.env`; yoksa ilk bulunan sablon (Fix #361 adlari dahil)."""
    return next((v for name in _ENV_FILES if (v := _dotenv(repo_dir / name))), {})


def has_compose(repo_dir: Path) -> bool:
    from backend.services import sidecars
    if any((repo_dir / f).exists() for f in sidecars.COMPOSE_FILES) or sidecars.dev_compose(repo_dir) is not None:
        return True
    # Belirsiz (birden cok aday) ya da veritabani tanimlamayan compose dosyasi da "compose var" sayilir: o repolar eskisi gibi kalir
    for d in ("", *sidecars.DEV_COMPOSE_DIRS):
        folder = repo_dir / d if d else repo_dir
        if folder.is_dir() and any(f.is_file() and f.suffix.lower() in (".yml", ".yaml")
                                   and ("compose" in f.name.lower() or "dev" in f.name.lower()) for f in folder.iterdir()):
            return True
    return False


def _migration_owner(env: dict[str, str], app_user: str) -> Optional[tuple[str, Optional[str]]]:
    """Fix #868 (shipkeepdev/shipkeep): `MIGRATION_DATABASE_URL` yerel ve DATABASE_URL'den FARKLI bir kullanici bildiriyorsa
    veritabaninin sahibi/yoneticisi odur (`prisma migrate` once bu URL'yi okur; kisitli uygulama rolunu depo kendi betigiyle sonradan
    acar). Yan servis o kullanici/parola ile kurulur. Sinyal yoksa (yok, uzak, ayni kullanici, gecersiz ad) None: davranis ayni."""
    m = _URL.match(env.get("MIGRATION_DATABASE_URL", ""))
    if m is None or m.group("scheme").lower().split("+")[0] not in ("postgres", "postgresql"):
        return None
    if (m.group("host") or "").lower() not in _LOCAL:
        return None
    user, pw = m.group("user") or "", m.group("pw")
    if not user or user == app_user or not _USER.fullmatch(user):
        return None
    return user, pw


def _pg(env: dict[str, str]) -> Optional[dict]:
    """{user, pw, db, port} yalniz bildirilen TUM postgres adresleri yerelse ve DATABASE_URL varsa."""
    first = None
    for key in _PG_KEYS:
        m = _URL.match(env.get(key, ""))
        if m is None or m.group("scheme").lower().split("+")[0] not in ("postgres", "postgresql"):  # Fix #617: +asyncpg
            continue
        if (m.group("host") or "").lower() not in _LOCAL:
            return None  # uzak sunucu: insan girdisi, dokunma
        if key == "DATABASE_URL":
            first = m
    if first is None:
        return None
    user, pw = first.group("user") or "", first.group("pw")
    if (owner := _migration_owner(env, user)) is not None:  # Fix #868
        user, pw = owner
    db = (first.group("rest") or "").lstrip("/").split("?")[0].split("#")[0]
    return {"user": user if _USER.fullmatch(user) else "postgres",
            "pw": pw if pw and _PASS.fullmatch(pw) else None,
            "db": db if _NAME.fullmatch(db) else None, "port": int(first.group("port") or PG_PORT)}


def _redis(env: dict[str, str]) -> Optional[dict]:
    """{pw, port} REDIS_URL (redis://) / REDIS_HOST yerelse; uzak REDIS_URL ya da REDIS_HOST varsa None."""
    port, pw, seen = REDIS_PORT, None, False
    if url := env.get("REDIS_URL"):
        m = _URL.match(url)
        if m is None or m.group("scheme").lower() != "redis" or (m.group("host") or "").lower() not in _LOCAL:
            return None
        seen, port = True, int(m.group("port") or REDIS_PORT)
        pw = m.group("pw") or None
    if host := env.get("REDIS_HOST"):
        if host.lower() not in _LOCAL:
            return None
        seen = True
        if (p := env.get("REDIS_PORT", "")).isdigit():
            port = int(p)
    if not seen:
        return None
    pw = pw or env.get("REDIS_PASS") or env.get("REDIS_PASSWORD") or None
    pw = None if pw in ("null", "(null)") else pw  # Fix #493: Laravel'de `null` parola yok demektir
    return {"pw": pw if pw and _PASS.fullmatch(pw) else None, "port": port}


def services(repo_dir: Path, existing: list[dict]) -> list[dict]:
    """`sidecars.infra_services` ile ayni bicimde yan servis girdileri; kosul yoksa []."""
    if has_compose(repo_dir):
        return []
    env = env_values(repo_dir)
    has = lambda *keys: any(k in str(s.get("image", "")) for s in existing for k in keys)  # noqa: E731
    out = []
    if not has("postgres", "postgis", "pgvector") and (pg := _pg(env)):
        pe = [f"POSTGRES_USER={pg['user']}"] + ([f"POSTGRES_DB={pg['db']}"] if pg["db"] else [])
        pe.append(f"POSTGRES_PASSWORD={pg['pw']}" if pg["pw"] else "POSTGRES_HOST_AUTH_METHOD=trust")
        out.append({"name": "postgres", "image": PG_IMAGE, "env": pe, "auth_defaults": [], "command": [], "env_loopback": True,
                    "ports": [pg["port"]], "port_pairs": [(pg["port"], PG_PORT)]})
    if not has("redis", "valkey", "keydb") and (rd := _redis(env)):
        cmd = ["redis-server", "--requirepass", rd["pw"]] if rd["pw"] else []
        out.append({"name": "redis", "image": REDIS_IMAGE, "env": [], "auth_defaults": [], "command": cmd, "env_loopback": True,
                    "ports": [rd["port"]], "port_pairs": [(rd["port"], REDIS_PORT)]})
    return out
