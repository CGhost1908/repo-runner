"""Fix #493: Laravel deposu `.env.example`de DB_CONNECTION yazmadan yerel veritabani bildiriyor -> yan servis.

Imza (eusonlito/GPS-Tracker): DB_HOST=127.0.0.1, DB_PORT=3306, DB_DATABASE=gpstracker, kullanici/parola bos; surucu yalniz
config/database.php'de (`env('DB_CONNECTION', 'mysql')`). Gunluk: `could not find driver (Connection: mysql, Host: 127.0.0.1)`.
Surucu config varsayilanindan okunur; adres loopback ve standart portta degilse hicbir sey yapilmaz. Bos giris yerine yalniz
yan servise ait uretilmis kullanici/parola verilir; dolu giris aynen kullanilir. Redis yalniz cache/kuyruk/oturum onu
kullaniyorsa kurulur.
"""
import re
from pathlib import Path
from typing import Optional

from backend.services import disposable_db

_DEFAULT = re.compile(r"['\"]default['\"]\s*=>\s*env\(\s*['\"]DB_CONNECTION['\"]\s*,\s*['\"](\w+)['\"]")
_KIND = {"mysql": "mysql", "mariadb": "mysql", "pgsql": "postgres"}
_LOCAL = frozenset({"localhost", "127.0.0.1"})
_REDIS_USERS = ("CACHE_DRIVER", "CACHE_STORE", "QUEUE_CONNECTION", "SESSION_DRIVER")


def _env(repo_dir: Path) -> dict[str, str]:
    from backend.services.env_loopback_sidecar import _dotenv
    values = _dotenv(repo_dir / ".env") or _dotenv(repo_dir / ".env.example")
    return {k: ("" if v.lower() in ("null", "(null)", "empty") else v) for k, v in values.items()}


def implicit_driver(repo_dir: Path) -> Optional[str]:
    """DB_CONNECTION hic yazilmamis ama DB_HOST yazilmissa config/database.php varsayilani (mysql/mariadb/pgsql)."""
    env = _env(repo_dir)
    config = repo_dir / "config" / "database.php"
    if not (repo_dir / "artisan").is_file() or "DB_CONNECTION" in env or not env.get("DB_HOST") or not config.is_file():
        return None
    found = _DEFAULT.search(config.read_text(encoding="utf-8", errors="ignore"))
    return found.group(1) if found and found.group(1) in _KIND else None


# Fix #616 (RetroAchievements/RAWeb config/database.php:101): `.env` predis diyor, ama compose'un verdigi LARAVEL_SAIL ile
# config phpredis'i seciyor; resmi php imajinda eklenti yok -> `Class "Redis" not found`, kok adres 500.
_CLIENT = re.compile(r"['\"]client['\"]\s*=>\s*([^\n]+)")
_SAIL_CLIENT = re.compile(r"env\(\s*['\"]LARAVEL_SAIL['\"]\s*\)\s*\?\s*['\"]phpredis['\"]")
_ENV_CLIENT = re.compile(r"env\(\s*['\"]REDIS_CLIENT['\"]\s*,\s*['\"]phpredis['\"]\s*\)")


def _client(repo_dir: Path, env: dict[str, str]) -> Optional[str]:
    """Uygulamanin gercekten kullanacagi istemci: Sail kosulu, sonra REDIS_CLIENT, sonra config varsayilani."""
    config = repo_dir / "config" / "database.php"
    found = _CLIENT.search(config.read_text(encoding="utf-8", errors="ignore")) if config.is_file() else None
    line = found.group(1) if found else ""
    if _SAIL_CLIENT.search(line) and env.get("APP_ENV", "local") == "local":
        from backend.services import compose_full_env
        if compose_full_env.main_app_env(repo_dir, "/app").get("LARAVEL_SAIL"):
            return "phpredis"
    return env.get("REDIS_CLIENT") or ("phpredis" if _ENV_CLIENT.search(line) else None)


def needs_phpredis(repo_dir: Path) -> bool:
    if not (repo_dir / "artisan").is_file():
        return False
    env = _env(repo_dir)
    return any(env.get(k) == "redis" for k in _REDIS_USERS) and _client(repo_dir, env) == "phpredis"


def services(repo_dir: Path, existing: list[dict]) -> list[dict]:
    driver = implicit_driver(repo_dir)
    if driver is None or disposable_db.under_other_compose(repo_dir):
        return []
    env, kind = _env(repo_dir), _KIND[driver]
    port = str(disposable_db.PORT[kind])
    if env["DB_HOST"] not in _LOCAL or (env.get("DB_PORT") or port) != port or disposable_db.has(kind, existing):
        return []
    user, password = env.get("DB_USERNAME", ""), env.get("DB_PASSWORD", "")
    app_env: dict[str, str] = {}
    if not user or (user != "root" and not password):
        user, password = user or disposable_db.GENERATED_USER, disposable_db.generated_password(str(repo_dir.resolve()))
        app_env = {"DB_USERNAME": user, "DB_PASSWORD": password}
    entry = disposable_db.service(kind, kind, user, password, env.get("DB_DATABASE", ""))
    if entry is None:
        return []
    out = [{**entry, "app_env": app_env, "native_env": True}]
    redis_local = env.get("REDIS_HOST", "") in _LOCAL and (env.get("REDIS_PORT") or "6379") == "6379"
    if redis_local and any(env.get(k) == "redis" for k in _REDIS_USERS) and not disposable_db.has("redis", existing):
        if redis := disposable_db.service("redis", "redis", password=env.get("REDIS_PASSWORD", "")):
            out.append(redis)
    return out
