"""Fix #812: compose'suz Spring Boot deposu veritabanini ayar dosyasinda yerel bildiriyor -> atilabilir yan servis.

Imza: cezarykluczynski/stapi (38e81f0): `server/src/main/resources/application.properties` icinde
`jdbc:postgresql://localhost/stapi`, hikari kullanicisi/parolasi; gunluk `Connection to localhost:5432 refused`.
Adres, kullanici, parola ve veritabani dosyadaki degerlerdir. Etkin profillerin dosyalari Spring'in sirasiyla ustune biner;
`${AD:varsayilan}` varsayilana cozulur. Uzak adres, baska port ya da cozulemeyen deger varsa kural susar.
Semasi bildirilmis Postgres'te (`hikari.schema`, Liquibase `default-schema`) bos sunucuda sema da yaratilir: Liquibase kendi
semasini kuramaz (deponun kendi betigi de `CREATE SCHEMA` calistirir).
"""
import re
import tempfile
from pathlib import Path
from typing import Optional

import yaml

from backend.services.config_loopback_sidecar import _IMAGE, _LOCAL, _NAME, _PASS, _PORT, _USER, _env
from backend.services.stack_info import read_text_any

_JDBC = re.compile(r"^jdbc:(?P<kind>postgresql|mysql|mariadb)://(?P<host>\[[^\]]+\]|[^:/?]+)(?::(?P<port>\d+))?/(?P<db>\w+)(?:[?;].*)?$")
_PLACEHOLDER = re.compile(r"\$\{([^${}:]+)(?::([^${}]*))?\}")
_PROPERTY = re.compile(r"^\s*([\w.\-\[\]]+)\s*[=:]\s*(.*?)\s*$")
_SCHEMA_KEYS = ("spring.datasource.hikari.schema", "spring.liquibase.defaultschema", "spring.jpa.properties.hibernate.defaultschema")
MAX_DEPTH = 5


def _key(name: str) -> str:
    """Spring'in esnek eslemesi: `default-schema`, `default_schema` ve `defaultSchema` aynidir."""
    return re.sub(r"[-_]", "", name).lower()


def _flatten(node, prefix: str = "") -> dict[str, str]:
    if isinstance(node, dict):
        return {k: v for name, child in node.items() for k, v in _flatten(child, f"{prefix}{name}.").items()}
    if isinstance(node, list):
        return {_key(prefix[:-1]): ",".join(map(str, node))}
    return {} if node is None else {_key(prefix[:-1]): str(node)}


def _read(folder: Path, stem: str) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        for ext in (".yml", ".yaml"):
            if (folder / (stem + ext)).is_file():
                for doc in yaml.safe_load_all(read_text_any(folder / (stem + ext))):
                    flat = _flatten(doc)
                    if "spring.config.activate.onprofile" not in flat and "spring.profiles" not in flat:
                        values = {**values, **flat}
        if (folder / f"{stem}.properties").is_file():
            lines = [m for line in read_text_any(folder / f"{stem}.properties").splitlines()
                     if not line.lstrip().startswith(("#", "!")) and (m := _PROPERTY.match(line))]
            values = {**values, **{_key(m.group(1)): m.group(2) for m in lines}}
    except (OSError, yaml.YAMLError):
        return {}
    return values


def settings(module: Path) -> dict[str, str]:
    folder = module / "src" / "main" / "resources"
    base = _read(folder, "application")
    for profile in re.split(r"[,\s]+", resolve(base.get("spring.profiles.active", ""), base) or ""):
        if re.fullmatch(r"[\w-]+", profile):
            base = {**base, **_read(folder, f"application-{profile}")}
    return base


def resolve(value: str, values: dict[str, str]) -> Optional[str]:
    """`${AD:varsayilan}` ve dosyadaki baska anahtara gonderme cozulur; cozulemeyen ad varsa None."""
    for _ in range(MAX_DEPTH):
        found = _PLACEHOLDER.search(value)
        if not found:
            return value
        known = values.get(_key(found.group(1)), found.group(2))
        if known is None:
            return None
        value = value[:found.start()] + known + value[found.end():]
    return None


def _module(repo_dir: Path) -> Path:
    from backend.services import gradle_modules, maven_modules
    if (repo_dir / "pom.xml").is_file():
        name = maven_modules.select_module(repo_dir)
    else:
        name = (gradle_modules.boot_module(repo_dir) or "").strip(":").replace(":", "/")
    return repo_dir / name if name else repo_dir


def _schema_file(schema: str) -> Path:
    target = Path(tempfile.gettempdir()) / "repo-runner" / f"schema-{schema}.sql"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f'CREATE SCHEMA IF NOT EXISTS "{schema}";\n', encoding="utf-8")
    return target


def _login(values: dict[str, str]) -> Optional[tuple[str, dict]]:
    def get(*names: str) -> Optional[str]:
        return next((resolve(values[n], values) for n in names if n in values), "")
    url = _JDBC.match(get("spring.datasource.url", "spring.datasource.hikari.jdbcurl", "spring.datasource.jdbcurl") or "")
    if not url:
        return None
    kind = "postgres" if url.group("kind") == "postgresql" else "mysql"
    user = get("spring.datasource.username", "spring.datasource.hikari.username")
    password = get("spring.datasource.password", "spring.datasource.hikari.password")
    if url.group("host").lower() not in _LOCAL or int(url.group("port") or _PORT[kind]) != _PORT[kind]:
        return None
    if user is None or password is None or not _USER.fullmatch(user) or not _PASS.fullmatch(password):
        return None
    return kind, {"user": user, "pw": password, "db": url.group("db")}


def services(repo_dir: Path, existing: list[dict]) -> list[dict]:
    """`sidecars.infra_services` ile ayni bicimde en cok bir veritabani girdisi; kosul yoksa []."""
    from backend.services.disposable_db import under_other_compose
    from backend.services.env_loopback_sidecar import has_compose
    if not any((repo_dir / n).is_file() for n in ("pom.xml", "build.gradle", "build.gradle.kts")):
        return []
    if has_compose(repo_dir) or under_other_compose(repo_dir):
        return []
    values = settings(_module(repo_dir))
    found = _login(values)
    if not found:
        return []
    kind, login = found
    if any(w in str(s.get("image", "")) for s in existing for w in ("postgres", "postgis", "mysql", "mariadb")):
        return []
    if kind == "mysql" and login["user"] != "root" and not login["pw"]:
        return []
    entry = {"name": kind, "image": _IMAGE[kind], "env": _env(kind, login), "auth_defaults": [], "command": [],
             "ports": [_PORT[kind]], "port_pairs": [(_PORT[kind], _PORT[kind])]}
    schemas = {resolve(values[k], values) for k in map(_key, _SCHEMA_KEYS) if k in values} - {None, "", "public"}
    if kind == "postgres" and len(schemas) == 1 and _NAME.fullmatch(schema := schemas.pop()):
        entry["files"] = [(_schema_file(schema), f"/docker-entrypoint-initdb.d/schema-{schema}.sql")]
    return [entry]
