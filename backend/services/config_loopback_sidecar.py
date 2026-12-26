"""Fix #487: compose'suz depo, ayar DOSYASINDA yerel MySQL/PostgreSQL/Redis bildiriyor -> atilabilir yan servis.

Imza (MQEnergy/go-skeleton): `configs/config.dev.yaml` icinde `root:123456@tcp(127.0.0.1:3306)/go_skeleton` ve redis
127.0.0.1:6379 / parola 123456; gunluk `dial tcp 127.0.0.1:3306: connect: connection refused`, sonra redis icin panic. Fix #363
ayni durumu yalniz `.env` icin cozuyordu.
Kural (hepsi birden): compose yok; ayar dosyasi gelistirme (dev/local/development) ya da eksiz ayar dosyasi; o turdeki TUM
adresler loopback ve standart portta; bolum kapali (`enabled: false`) degil; bagimlilik dosyasi o istemciyi iceriyor. Kullanici,
parola ve veritabani dosyadaki degerlerdir, uydurulmaz. `database/<veritabani adi>.sql` dokumu varsa bos sunucuya yuklenir.
Fix #845 (qarax/qarax ae57e69): `configuration/base.yaml` duzeni; `database:` bolumu tur yazmaz, turu standart portu
(5432/3306) soyler, ad `database_name` anahtarindadir. Gunluk: `Failed to run migrations: ... Connection refused`.
"""
import json
import re
import tomllib
from pathlib import Path
from typing import Iterator, Optional
from urllib.parse import unquote

import yaml

_DIRS = ("", "config", "configs", "conf", "etc", "configuration")
_STEMS = ("config", "app", "application", "settings", "default", "base")
_ROLES = (".dev", ".local", ".development", "-dev", "-local", "")  # tercih sirasi; prod/test dosyasi okunmaz
_EXTS = (".yaml", ".yml", ".toml", ".json")
_MANIFESTS = ("go.mod", "package.json", "requirements.txt", "pyproject.toml", "Cargo.toml", "composer.json", "Gemfile")
_CLIENT = {"mysql": re.compile(r"mysql|mariadb", re.I), "redis": re.compile(r"redis", re.I),
           "postgres": re.compile(r"postgres|pgx|lib/pq|\bpg\b|psycopg|asyncpg", re.I)}
_PORT = {"mysql": 3306, "postgres": 5432, "redis": 6379}
_IMAGE = {"mysql": "mysql:8.0", "postgres": "postgres:16-alpine", "redis": "redis:7-alpine"}
_LOCAL = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})
_GO_DSN = re.compile(r"^(?P<user>[^:@/\s]+)(?::(?P<pw>[^@]*))?@tcp\((?P<host>\[[^\]]+\]|[^:)]+)(?::(?P<port>\d+))?\)/(?P<db>\w*)")
_URL = re.compile(r"^(?P<kind>mysql|postgres(?:ql)?|redis)(?:\+\w+)?://(?:(?P<user>[^:@/]*)(?::(?P<pw>[^@/]*))?@)?"
                  r"(?P<host>\[[^\]]+\]|[^:/?#]+)(?::(?P<port>\d+))?(?:/(?P<db>\w*))?")
_PG_KV = re.compile(r"\b(host|port|user|password|dbname)=(\S+)")
_USER, _NAME = re.compile(r"[A-Za-z_][\w.-]{0,31}"), re.compile(r"\w{1,64}")
_PASS = re.compile(r"[^\s'\"`$\\{}<>]{0,64}")
_SQL_DIRS = ("", "database", "db", "sql", "scripts", "docs", "docs/sql", "deploy/sql")
MAX_BYTES, MAX_SQL = 300_000, 20 * 1024 * 1024


def _load(path: Path):
    try:
        if path.is_symlink() or path.stat().st_size > MAX_BYTES:
            return None
        text = path.read_text(encoding="utf-8-sig", errors="ignore")
        if path.suffix == ".toml":
            return tomllib.loads(text)
        return json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
    except (OSError, ValueError, yaml.YAMLError):
        return None


def config_file(repo_dir: Path) -> Optional[dict]:
    """Ilk bulunan gelistirme ayar dosyasinin icerigi (sozluk) ya da None."""
    for role in _ROLES:
        for folder in _DIRS:
            for stem in _STEMS:
                for ext in _EXTS:
                    path = repo_dir / folder / f"{stem}{role}{ext}"
                    if path.is_file() and isinstance(data := _load(path), dict):
                        return data
    return None


def _walk(node, section: str = "") -> Iterator[tuple[str, dict]]:
    """Acik bolumler (`enabled`/`enable` false olanlar ve altlari atlanir)."""
    if not isinstance(node, dict):
        return
    if any(str(k).lower() in ("enabled", "enable") and v is False for k, v in node.items()):
        return
    yield section, node
    for key, val in node.items():
        for item in val if isinstance(val, list) else [val]:
            yield from _walk(item, str(key).lower())


def _strings(node: dict) -> Iterator[str]:
    for val in node.values():
        for item in val if isinstance(val, list) else [val]:
            if isinstance(item, str):
                yield item.strip()


def _from_string(text: str) -> Optional[dict]:
    if m := _GO_DSN.match(text):
        return {"kind": "mysql", **m.groupdict()}
    if m := _URL.match(text):
        found = {**m.groupdict(), "kind": "postgres" if m.group("kind").startswith("postgres") else m.group("kind")}
        return {**found, "pw": unquote(found["pw"]) if found["pw"] else found["pw"]}
    kv = dict(_PG_KV.findall(text))
    if "host" in kv and "user" in kv:
        return {"kind": "postgres", "user": kv["user"], "pw": kv.get("password"), "host": kv["host"], "port": kv.get("port"), "db": kv.get("dbname")}
    return None


def _from_section(section: str, node: dict) -> Optional[dict]:
    low = {str(k).lower().replace("-", "").replace("_", ""): v for k, v in node.items() if not isinstance(v, (dict, list))}
    label = str(low.get("driver") or low.get("type") or low.get("dialect") or section).lower()
    kind = next((k for k, rx in _CLIENT.items() if rx.search(label)), None)
    if kind is None and section in ("database", "db"):  # Fix #845
        kind = next((k for k in ("postgres", "mysql") if str(low.get("port")) == str(_PORT[k])), None)
    host = str(low.get("host") or low.get("addr") or low.get("address") or "").strip()
    if kind is None or not host or "://" in host or "(" in host:
        return None
    host, _, tail = host.partition(":") if host.count(":") == 1 else (host, "", "")
    return {"kind": kind, "host": host, "port": tail or low.get("port"), "user": low.get("username") or low.get("user"),
            "pw": low.get("password") or low.get("pass"), "db": low.get("dbname") or low.get("database") or low.get("databasename") or low.get("name")}


def declared(data: dict) -> dict[str, dict]:
    """tur -> giris; o turde uzak adres, baska port ya da guvensiz deger varsa tur hic donmez."""
    sections = list(_walk(data))
    sqlite = any(str(v).lower().startswith("sqlite") for _, n in sections for k, v in n.items() if str(k).lower() in ("driver", "type", "dialect"))
    found: dict[str, dict] = {}
    refused: set[str] = set()
    for section, node in sections:
        entries = [_from_string(s) for s in _strings(node)] + ([] if sqlite and "redis" not in section else [_from_section(section, node)])
        for item in filter(None, entries):
            kind = item["kind"]
            login = {"user": str(item.get("user") or ""), "pw": str(item["pw"]) if item.get("pw") is not None else "",
                     "db": str(item.get("db") or "")}
            ok = (str(item["host"]).lower() in _LOCAL and str(item.get("port") or _PORT[kind]) == str(_PORT[kind])
                  and _PASS.fullmatch(login["pw"]))
            if kind != "redis":
                ok = ok and _USER.fullmatch(login["user"]) and (not login["db"] or _NAME.fullmatch(login["db"]))
            if ok:
                found.setdefault(kind, login)
            else:
                refused.add(kind)
    return {k: v for k, v in found.items() if k not in refused}


def _dump(repo_dir: Path, db: str) -> Optional[Path]:
    """Adi veritabaninin adi olan tek SQL dokumu."""
    hits = [f for d in _SQL_DIRS if db and (f := repo_dir / d / f"{db}.sql").is_file() and not f.is_symlink() and f.stat().st_size <= MAX_SQL]
    return hits[0].resolve() if len(hits) == 1 else None


def _env(kind: str, login: dict) -> list[str]:
    if kind == "postgres":
        auth = f"POSTGRES_PASSWORD={login['pw']}" if login["pw"] else "POSTGRES_HOST_AUTH_METHOD=trust"
        return [f"POSTGRES_USER={login['user']}", auth] + ([f"POSTGRES_DB={login['db']}"] if login["db"] else [])
    env = [f"MYSQL_DATABASE={login['db']}"] if login["db"] else []
    if login["user"] == "root":
        return env + [f"MYSQL_ROOT_PASSWORD={login['pw']}" if login["pw"] else "MYSQL_ALLOW_EMPTY_PASSWORD=yes"]
    return env + [f"MYSQL_USER={login['user']}", f"MYSQL_PASSWORD={login['pw']}", "MYSQL_RANDOM_ROOT_PASSWORD=yes"]


def services(repo_dir: Path, existing: list[dict]) -> list[dict]:
    """`sidecars.infra_services` ile ayni bicimde yan servis girdileri; kosul yoksa []."""
    from backend.services.disposable_db import under_other_compose
    from backend.services.env_loopback_sidecar import has_compose
    data = None if has_compose(repo_dir) or under_other_compose(repo_dir) else config_file(repo_dir)
    if data is None:
        return []
    manifest = "\n".join((repo_dir / n).read_text(encoding="utf-8", errors="ignore") for n in _MANIFESTS if (repo_dir / n).is_file())
    if "[workspace]" in manifest:  # Fix #845: Cargo calisma alaninda istemci uye pakette yazar
        members = sorted([*repo_dir.glob("*/Cargo.toml"), *repo_dir.glob("crates/*/Cargo.toml")])[:40]
        manifest += "\n".join(f.read_text(encoding="utf-8", errors="ignore") for f in members)
    out = []
    for kind, login in declared(data).items():
        same = ("mysql", "mariadb") if kind == "mysql" else (kind,)
        if not _CLIENT[kind].search(manifest) or any(w in str(s.get("image", "")) for s in existing for w in same):
            continue
        if kind == "mysql" and login["user"] != "root" and not login["pw"]:
            continue
        redis_cmd = ["redis-server", "--requirepass", login["pw"]] if kind == "redis" and login["pw"] else []
        entry = {"name": kind, "image": _IMAGE[kind], "env": [] if kind == "redis" else _env(kind, login), "auth_defaults": [],
                 "command": redis_cmd, "ports": [_PORT[kind]], "port_pairs": [(_PORT[kind], _PORT[kind])]}
        if kind != "redis" and (dump := _dump(repo_dir, login["db"])):
            entry["files"] = [(dump, f"/docker-entrypoint-initdb.d/{dump.name}")]
        out.append(entry)
    return out
