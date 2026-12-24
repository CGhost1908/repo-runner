"""Fix #491-#493 ortak parcalari: atilabilir veritabani yan servisi girdisi ve bu surec icin uretilen parola."""
import re
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Optional

PORT = {"mysql": 3306, "postgres": 5432, "redis": 6379}
IMAGE = {"mysql": "mysql:8.0", "postgres": "postgres:16-alpine", "redis": "redis:7-alpine"}
_SAME = {"mysql": ("mysql", "mariadb"), "postgres": ("postgres", "postgis", "pgvector"), "redis": ("redis", "valkey", "keydb")}
_USER, _NAME = re.compile(r"[A-Za-z_][\w.-]{0,31}"), re.compile(r"[\w-]{1,64}")
_PASS = re.compile(r"[^\s'\"`$\\{}<>]{0,64}")
GENERATED_USER = "runner"


@lru_cache(maxsize=256)
def generated_password(repo_dir: str) -> str:
    """Yalniz atilabilir yan servis icin; ayni surecte ayni depo hep ayni degeri alir (plan ve pod uyusur)."""
    return secrets.token_hex(12)


def has(kind: str, services: list[dict]) -> bool:
    return any(k in str(s.get("image", "")) for s in services for k in _SAME[kind])


def under_other_compose(repo_dir: Path) -> bool:
    """Alt klasorse ve ust klasorlerden birinde (deponun kokune, `.git`e kadar) compose varsa: karar ust compose'undur."""
    from backend.services.sidecars import COMPOSE_FILES
    here = repo_dir.resolve()
    if (here / ".git").exists():
        return False
    for parent in list(here.parents)[:4]:
        if any((parent / f).is_file() for f in COMPOSE_FILES):
            return True
        if (parent / ".git").exists():
            return False
    return False


def service(kind: str, name: str, user: str = "", password: str = "", db: str = "") -> Optional[dict]:
    """`sidecars.infra_services` bicimindeki girdi; deger guvenli degilse None."""
    if not _PASS.fullmatch(password) or (kind != "redis" and not _USER.fullmatch(user)) or (db and not _NAME.fullmatch(db)):
        return None
    env: list[str] = []
    command: list[str] = []
    if kind == "redis":
        command = ["redis-server", "--requirepass", password] if password else []
    elif kind == "postgres":
        env = [f"POSTGRES_USER={user}", f"POSTGRES_PASSWORD={password}" if password else "POSTGRES_HOST_AUTH_METHOD=trust"]
        env += [f"POSTGRES_DB={db}"] if db else []
    else:
        env = [f"MYSQL_DATABASE={db}"] if db else []
        if user == "root":
            env.append(f"MYSQL_ROOT_PASSWORD={password}" if password else "MYSQL_ALLOW_EMPTY_PASSWORD=yes")
        elif not password:
            return None
        else:
            env += [f"MYSQL_USER={user}", f"MYSQL_PASSWORD={password}", "MYSQL_RANDOM_ROOT_PASSWORD=yes"]
    return {"name": name, "image": IMAGE[kind], "env": env, "auth_defaults": [], "command": command,
            "ports": [PORT[kind]], "port_pairs": [(PORT[kind], PORT[kind])]}
