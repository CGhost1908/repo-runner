"""Fix #608: sablondaki YER TUTUCU veritabani girisi, kurulan yan servisin gercek girisiyle degistirilir.

Kanit (yfge/ai-video-studio): `ai-pic-backend/.env.example` `mysql+pymysql://username:password@localhost:3306/ai_video_studio`;
compose'un MySQL'i `MYSQL_ROOT_PASSWORD: ai-video`, `13306:3306`. Uygulama ve sema gocu (#488) sablonu okuyup
`Access denied for user 'username'@'172.17.0.1' (using password: YES)` ile dustu.
#647 compose'suz Django'da yan servisi KENDISI kurar; burada yan servis zaten var, yalniz uygulamanin girisi yanlis.

Kural (hepsi birden): pod'da bu turden tek veritabani var; adresin sunucusu loopback ya da yan servisin adi; kullanici adi
acik bir yer tutucu; giris yan servisinkiyle ayni degil. Kullanicinin kosuya verdigi degerler, uzak adresler ve gercek
gorunen kullanici adlari degismez. Yeni deger yalniz yan servisin kendi ortamindan gelir ve gunluge yazilmaz.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import quote, unquote

from backend.services import disposable_db, sidecars
from backend.services.env_loopback_sidecar import env_values

_USER = re.compile(r"<[^>]*>|x{3,}|(?:your)?[-_]?(?:(?:db|database|mysql|postgres|pg)[-_]?)?user(?:[-_]?name)?|"
                   r"dummy|change[-_]?me|placeholder", re.IGNORECASE)
_URL = re.compile(r"(?P<scheme>(?P<kind>postgres(?:ql)?|mysql2?|mariadb)(?:\+\w+)?)://(?P<user>[^:@/]+)(?::(?P<pw>[^@/]*))?@"
                  r"(?P<host>[^:/?#@]+)(?::\d+)?(?:/(?P<db>[^?#]*))?(?P<rest>[?#].*)?", re.IGNORECASE)
_KIND = {"postgres": "postgres", "postgresql": "postgres", "mysql": "mysql", "mysql2": "mysql", "mariadb": "mysql"}


def _clean(value: object) -> str:
    return str(value).strip().strip("\"'")


def is_placeholder_url(value: object) -> bool:
    m = _URL.fullmatch(_clean(value))
    return bool(m and _USER.fullmatch(unquote(m["user"])))


def _database(infra: list[dict], kind: str) -> Optional[dict]:
    found = [s for s in infra if disposable_db.has(kind, [s])]
    return found[0] if len(found) == 1 else None


def _login(service: dict, kind: str) -> Optional[tuple[str, str, str]]:
    """Yan servisin ortamindaki (kullanici, parola, veritabani); giris belli degilse None."""
    env = dict(str(e).split("=", 1) for e in service.get("env") or [] if "=" in str(e))
    if kind == "postgres":
        user, password = env.get("POSTGRES_USER") or "postgres", env.get("POSTGRES_PASSWORD") or ""
        if not password and env.get("POSTGRES_HOST_AUTH_METHOD") != "trust":
            return None
        return user, password, env.get("POSTGRES_DB") or user

    def pick(name: str) -> Optional[str]:
        return env.get(f"MYSQL_{name}") or env.get(f"MARIADB_{name}")
    db = pick("DATABASE") or ""
    if (user := pick("USER")) and (password := pick("PASSWORD")):
        return user, password, db
    if password := pick("ROOT_PASSWORD"):
        return "root", password, db
    return ("root", "", db) if pick("ALLOW_EMPTY_PASSWORD") or pick("ALLOW_EMPTY_ROOT_PASSWORD") else None


def _host_port(service: dict, kind: str) -> int:
    default = disposable_db.PORT[kind]
    return next((host for host, cont in sidecars._pairs(service) if cont == default), default)


def _is_ours(host: str, service: dict) -> bool:
    return host.lower() in ("localhost", sidecars.LOOPBACK, *(str(n).lower() for n in (service["name"], *service.get("aliases", []))))


def _url(value: str, infra: list[dict]) -> Optional[str]:
    m = _URL.fullmatch(value)
    if not m or not _USER.fullmatch(unquote(m["user"])):
        return None
    kind = _KIND[m["kind"].lower()]
    service = _database(infra, kind)
    login = _login(service, kind) if service else None
    if login is None or not _is_ours(m["host"], service):
        return None
    user, password, db = login
    if (unquote(m["user"]), unquote(m["pw"] or "")) == (user, password):
        return None
    secret = f":{quote(password, safe='')}" if password else ""
    name = db or m["db"] or ""
    return f"{m['scheme']}://{quote(user, safe='')}{secret}@{sidecars.LOOPBACK}:{_host_port(service, kind)}/{name}{m['rest'] or ''}"


def _fields(values: dict[str, str], infra: list[dict]) -> dict[str, str]:
    """`DB_USER=username`, `DB_PASSWORD=...` bicimindeki ayri alanlar."""
    kinds = [k for k in ("mysql", "postgres") if _database(infra, k)]
    if len(kinds) != 1:
        return {}
    kind, service = kinds[0], _database(infra, kinds[0])
    login = _login(service, kind)
    for prefix in ("DB", "DATABASE", "MYSQL" if kind == "mysql" else "POSTGRES"):
        def key(*names: str) -> Optional[str]:
            return next((k for n in names if (k := f"{prefix}_{n}") in values), None)
        user, password, host = key("USER", "USERNAME"), key("PASSWORD", "PASS"), key("HOST")
        if not (login and user and password and host) or not _USER.fullmatch(values[user]) or not _is_ours(values[host], service):
            continue
        if (values[user], values[password]) == login[:2]:
            return {}
        out = {user: login[0], password: login[1], host: sidecars.LOOPBACK}
        if port := key("PORT"):
            out[port] = str(_host_port(service, kind))
        if login[2] and (name := key("NAME", "DATABASE", "DB")):
            out[name] = login[2]
        return out
    return {}


def env(folders: Iterable[Path], infra: list[dict], given: Iterable[str]) -> dict[str, str]:
    """{AD: yan servisin gercek girisi}. `folders`: once servisin, sonra deponun klasoru; `given`: kullanicinin verdigi adlar."""
    given, out = set(given), {}
    for folder in dict.fromkeys(folders):
        values = {k: _clean(v) for k, v in env_values(folder).items()}
        fields = _fields(values, infra)
        fields = {} if set(fields) & given else fields  # yarisi kullanicidan gelen giris karistirilmaz
        fixed = {**fields, **{k: u for k, v in values.items() if (u := _url(v, infra))}}
        out = {**fixed, **out}
    return {k: v for k, v in out.items() if k not in given}


def declared_with(declared: dict[str, str], cmd: list[str]) -> dict[str, str]:
    """Sema adiminin okudugu adresler: yer tutucu olanlar, sunucuya verilen `AD=deger` onekindeki gercek degerle."""
    prefix: dict[str, str] = {}
    for tok in cmd:
        name, eq, value = tok.partition("=")
        if not eq or not name.isidentifier():
            break
        prefix[name] = value
    return {k: prefix.get(k, v) if is_placeholder_url(v) else v for k, v in declared.items()}
