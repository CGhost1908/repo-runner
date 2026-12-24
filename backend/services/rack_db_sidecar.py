"""Fix #447: Rack/Sinatra (Rails DEGIL) uygulamasi config/db.yml(.sample) ile YEREL MySQL/PostgreSQL bekliyor, compose yok.

Imza: metaflop/metaflop-www `config/db.yml.sample` -> `development: adapter: mysql2, host: localhost, username: user,
password: pw`; Sequel uygulama yuklenirken baglanir. README'ler "ornegi kopyala, veritabanini kur" der; veritabani
atilabilir oldugundan yan servis olarak kurulur, kullanici/parola/ad reponun orneginden gelir, uydurulmaz.
Ornek dosya kopyalanirken `localhost` `127.0.0.1` yapilir: MySQL istemcisi `localhost`u TCP degil unix soketi sayar ve
yan servis ayri kapsayicidadir. Kullanicinin degistirdigi config dosyasina dokunulmaz.
"""
import re
from pathlib import Path
from typing import Optional

import yaml

_CONFIGS = ("config/db.yml", "config/database.yml", "db/config.yml")
_SUFFIXES = (".sample", ".example", ".dist", ".template")
_KINDS = {"mysql2": ("mariadb:11", 3306, "MARIADB"), "mysql": ("mariadb:11", 3306, "MARIADB"),
          "postgresql": ("postgres:16-alpine", 5432, "POSTGRES"), "postgres": ("postgres:16-alpine", 5432, "POSTGRES")}
_LOCAL = ("localhost", "127.0.0.1")
_SAFE = re.compile(r"[\w.!@-]{1,64}")
_MIGRATE_TASK = re.compile(r"""task\s*\(?\s*:?["']?db:migrate\b|namespace\s*\(?\s*:db\b[\s\S]*?task\s*\(?\s*:?["']?migrate\b""")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _is_rails(repo_dir: Path) -> bool:
    return (repo_dir / "bin" / "rails").exists() or bool(
        re.search(r"^\s*gem\s+['\"]rails['\"]", _read(repo_dir / "Gemfile"), re.MULTILINE))


def _source(repo_dir: Path) -> Optional[tuple[str, str]]:
    """(yapilandirma yolu, okunacak dosya): var olan yapilandirma, yoksa yanindaki tek ornek."""
    for rel in _CONFIGS:
        if (repo_dir / rel).is_file():
            return rel, rel
        found = [rel + s for s in _SUFFIXES if (repo_dir / (rel + s)).is_file()]
        if len(found) == 1:
            return rel, found[0]
    return None


def _development(data) -> Optional[dict]:
    """`development` blogu (en cok bir ust anahtarin altinda: `db: development:`)."""
    if not isinstance(data, dict):
        return None
    for node in (data, *(v for v in data.values() if isinstance(v, dict))):
        if isinstance(node.get("development"), dict):
            return node["development"]
    return None


def _login(repo_dir: Path) -> Optional[dict]:
    if not (repo_dir / "Gemfile").is_file() or _is_rails(repo_dir) or not (source := _source(repo_dir)):
        return None
    try:
        dev = _development(yaml.safe_load(_read(repo_dir / source[1])))
    except yaml.YAMLError:
        return None
    if not dev or dev.get("adapter") not in _KINDS or str(dev.get("host", "localhost")) not in _LOCAL:
        return None
    user, password, name = (str(dev.get(k) or "") for k in ("username", "password", "database"))
    if not _SAFE.fullmatch(user) or not _SAFE.fullmatch(name) or (password and not _SAFE.fullmatch(password)):
        return None
    return {"kind": _KINDS[dev["adapter"]], "user": user, "password": password, "database": name}


def service(repo_dir: Path) -> Optional[dict]:
    """`sidecars.infra_services` bicimindeki tek giris ya da None."""
    login = _login(repo_dir)
    if login is None:
        return None
    image, port, prefix = login["kind"]
    env = [f"{prefix}_USER={login['user']}", f"{prefix}_{'DB' if prefix == 'POSTGRES' else 'DATABASE'}={login['database']}"]
    if login["user"] == "root":
        env = env[1:]
        env += [f"{prefix}_ROOT_PASSWORD={login['password']}"] if login["password"] else []
    elif login["password"]:
        env.append(f"{prefix}_PASSWORD={login['password']}")
    from backend.services.sidecars import _default_auth_env
    defaults = _default_auth_env(image.split(":")[0], env)
    return {"name": "rackdb", "image": image, "env": env + defaults, "auth_defaults": defaults, "command": [],
            "ports": [port], "port_pairs": [(port, port)]}


def prepare_command(repo_dir: Path) -> str:
    """Sunucudan once kosacak `... && ` on eki: ornekten TCP'li yapilandirma ve varsa Rakefile'daki db:migrate."""
    if _login(repo_dir) is None:
        return ""
    target, used = _source(repo_dir)
    samples = [target + s for s in _SUFFIXES if (repo_dir / (target + s)).is_file()]
    steps = []
    # Fix #129 ornegi aynen kopyalamis olabilir: icerik ornekle ayniysa hala bizim uretimimizdir
    if len(samples) == 1 and (used != target or _read(repo_dir / target) == _read(repo_dir / samples[0])):
        steps.append(f"sed s/localhost/127.0.0.1/ {samples[0]} > {target}")
    if _MIGRATE_TASK.search(_read(repo_dir / "Rakefile")):
        steps.append("(bundle exec rake db:migrate || echo 'UYARI: db:migrate basarisiz, sunucu yine de baslatiliyor')")
    return "".join(f"{s} && " for s in steps)
