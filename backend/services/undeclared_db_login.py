"""Fix #777: compose veritabani servisi kullanici/veritabani adi bildirmiyorsa, uygulamanin acik ve tek degerli girisi kullanilir.

Imza: exa-studio/ApiVault (4e81b739): `FATAL: role "apivault" does not exist`. Kok compose'taki `database` yalniz imaj yaziyor;
giris `.env.dev`'deki COMPOSE_FILE'in andigi docker-compose.dev.yml'de ve backend/.env.dev'de (DB_USER/DB_NAME). `env_file` yok.
Dokunulmayan durumlar: compose kullanici ya da veritabani adini bildirmis, parola celisiyor, init betigi veritabanini kendisi
kuruyor, ayni turden iki servis var, kaynaklar farkli giris veriyor ya da herhangi biri uzak (noktali) bir adresi gosteriyor.
"""
import re
from pathlib import Path
from typing import Iterator, NamedTuple, Optional
from urllib.parse import unquote, urlsplit

import yaml

_FILES = (".env", ".env.dev", ".env.development", ".env.local", ".env.example", ".env.sample", ".env.template", ".env.dist")
_SKIP_DIRS = {"node_modules", "vendor", "dist", "build", "tests", "test"}
_USER, _NAME = re.compile(r"[A-Za-z_][\w-]{0,62}"), re.compile(r"\w[\w-]{0,62}")
_PASSWORD = re.compile(r"[^\s'\"`$\\{}<>]{0,64}")
_ENGINES = {"postgres": ("postg", "pgsql"), "mysql": ("mysql", "mariadb"), "mariadb": ("mysql", "mariadb")}
_IMAGE_KEYS = {"postgres": "POSTGRES", "mysql": "MYSQL", "mariadb": "MARIADB"}


class Login(NamedTuple):
    user: str
    password: str
    name: str


class _Unusable(Exception):
    """Uzak ya da belirsiz ayar: kural hic uygulanmaz."""


def _check_host(host: str) -> None:
    from backend.services.sidecars import _LOCAL_HOSTS
    if host.lower() not in _LOCAL_HOSTS and "." in host and host != "0.0.0.0":
        raise _Unusable(host)  # tek parcali ad (compose servisi) uzak olamaz


def _from_url(url: str, kind: str) -> Optional[Login]:
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return None
    if not any(e in parts.scheme.lower() for e in _ENGINES[kind]):
        return None
    _check_host(host)
    return Login(unquote(parts.username or ""), unquote(parts.password or ""), parts.path.strip("/"))


def _from_values(values: dict[str, str], kind: str) -> list[Login]:
    """Bir ortam dosyasindaki girisler; baska surucuyu anlatan `DB_*` kumesi sayilmaz."""
    from backend.services.sidecars import _DEV_PORT, _DEV_PREFIX
    found = [_from_url(values["DATABASE_URL"], kind)] if values.get("DATABASE_URL") else []
    for prefix in _DEV_PREFIX[kind]:
        def pick(*suffixes: str) -> str:
            return next((v for s in suffixes if (v := values.get(f"PG{s}" if prefix == "PG" else f"{prefix}_{s}"))), "")
        engine, port = pick("ENGINE", "CONNECTION", "DRIVER", "TYPE", "DIALECT").lower(), pick("PORT")
        if (engine and not any(e in engine for e in _ENGINES[kind])) or port not in ("", str(_DEV_PORT[kind])):
            continue
        if user := pick("USER", "USERNAME"):
            _check_host(pick("HOST", "HOSTNAME", "ADDR"))
            found.append(Login(user, pick("PASSWORD", "PASS"), pick("NAME", "DATABASE", "DB")))
    return [login for login in found if login]


def _overlay_env(repo_dir: Path, compose_file: str, service: str) -> dict[str, str]:
    """COMPOSE_FILE'in andigi depo ici dosyalarda ayni servisin `environment` degerleri."""
    from backend.services.sidecars import _env_map
    out: dict[str, str] = {}
    for rel in re.split(r"[:;]", compose_file):
        path = (repo_dir / rel.strip()).resolve()
        if not rel.strip() or not path.is_relative_to(repo_dir.resolve()) or not path.is_file():
            continue
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore"))
            env = _env_map(((data or {}).get("services") or {}).get(service, {}).get("environment"))
        except (yaml.YAMLError, OSError, AttributeError):
            continue
        out.update({k: str(v) for k, v in env.items() if v is not None})
    return out


def _sources(repo_dir: Path, service: str) -> Iterator[dict[str, str]]:
    from backend.services.sidecars import read_dotenv
    subdirs = sorted(d for d in repo_dir.iterdir() if d.is_dir() and d.name not in _SKIP_DIRS and not d.name.startswith("."))
    for folder in (repo_dir, *subdirs):
        for name in _FILES:
            if not (folder / name).is_file():
                continue
            values = read_dotenv(folder / name)
            yield values
            if folder == repo_dir and values.get("COMPOSE_FILE"):
                # POSTGRES_HOST burada servisin kendi adidir; adres denetimi yine gecerli
                yield _overlay_env(repo_dir, values["COMPOSE_FILE"], service)


def _single_login(repo_dir: Path, service: str, kind: str) -> Optional[Login]:
    try:
        logins = {login for values in _sources(repo_dir, service) for login in _from_values(values, kind)}
    except (_Unusable, OSError):
        return None
    if len(logins) != 1:
        return None
    login = logins.pop()
    usable = _USER.fullmatch(login.user) and _PASSWORD.fullmatch(login.password) and (not login.name or _NAME.fullmatch(login.name))
    return login if usable else None


def _settings(kind: str, login: Login) -> dict[str, str]:
    prefix = _IMAGE_KEYS[kind]
    name = {("POSTGRES_DB" if kind == "postgres" else f"{prefix}_DATABASE"): login.name} if login.name else {}
    if kind != "postgres" and login.user == "root":
        return {**name, **({f"{prefix}_ROOT_PASSWORD": login.password} if login.password else {})}
    if kind != "postgres" and not login.password:
        return {}  # MySQL imajlari parolasiz ek kullanici acmaz
    return {f"{prefix}_USER": login.user, **({f"{prefix}_PASSWORD": login.password} if login.password else {}), **name}


def follow(repo_dir: Path, service: str, svc: dict, kind: Optional[str], env: list[str], kinds: list[Optional[str]]) -> list[str]:
    """Yan servisin ortami; kural uymuyorsa `env` aynen doner. `kinds`: compose'taki servislerin veritabani turleri."""
    if kind not in _ENGINES or kinds.count(kind) != 1 or "docker-entrypoint-initdb.d" in str(svc.get("volumes") or ""):
        return env
    have = {k.strip(): v.strip() for k, _, v in (str(e).partition("=") for e in env)}
    if any(have.get(f"{p}_{s}") for p in _IMAGE_KEYS.values() for s in ("USER", "DB", "DATABASE")):
        return env
    login = _single_login(repo_dir, service, kind)
    want = _settings(kind, login) if login else {}
    if any(have.get(k) not in (None, "", v) for k, v in want.items()):
        return env
    return [e for e in env if str(e).split("=", 1)[0].strip() not in want] + [f"{k}={v}" for k, v in want.items()]
