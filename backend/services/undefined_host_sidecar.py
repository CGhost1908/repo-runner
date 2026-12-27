"""Fix #491: compose uygulamasi, compose'ta TANIMLANMAYAN bir veritabani adina baglaniyor -> o adla atilabilir yan servis.

Imza (sbaerlocher/savvy): `api` servisi `DATABASE_URL: postgres://postgres:postgres@postgres:5432/savvy` diyor; `postgres`
sunucusu yazarin kendi makinesindeki harici agda (`dde`, `external: true`). Depoyu calistiran kimsede o ag yok.
Kural: compose'ta `external: true` ag var; uygulama ortamindaki postgres/mysql/redis adresinin sunucusu noktasiz tek bir ad,
compose'ta servis/ad olarak yok ve port standart. Kullanici, parola, veritabani adresin kendi degerleridir. Noktali ad ya da
IP (gercek uzak sunucu) hic degistirilmez.
"""
import re
from pathlib import Path
from urllib.parse import unquote

import yaml

from backend.services import compose_details, disposable_db

_URL = re.compile(r"^(?P<kind>postgres(?:ql)?|mysql|mariadb|redis)(?:\+\w+)?://(?:(?P<user>[^:@/]*)(?::(?P<pw>[^@/]*))?@)?"
                  r"(?P<host>[A-Za-z][\w-]*)(?::(?P<port>\d+))?(?:/(?P<db>[\w-]*))?(?:\?.*)?$")
_KIND = {"postgresql": "postgres", "mariadb": "mysql"}


def _compose(repo_dir: Path) -> dict:
    from backend.services.sidecars import COMPOSE_FILES
    path = next((repo_dir / f for f in COMPOSE_FILES if (repo_dir / f).is_file()), None)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore")) if path else None
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def services(repo_dir: Path, existing: list[dict]) -> list[dict]:
    from backend.services.sidecars import compose_app_env
    data = _compose(repo_dir)
    nets, declared = data.get("networks"), data.get("services")
    if not isinstance(nets, dict) or not isinstance(declared, dict) or not any(
            isinstance(n, dict) and n.get("external") for n in nets.values()):
        return []
    known = {"localhost"} | {n for name, svc in declared.items() if isinstance(svc, dict)
                             for n in (str(name), *compose_details.aliases(str(name), svc))}
    out: list[dict] = []
    for value in compose_app_env(repo_dir).values():
        m = _URL.match(str(value).strip())
        if m is None or m.group("host") in known:
            continue
        kind = _KIND.get(m.group("kind"), m.group("kind"))
        if int(m.group("port") or disposable_db.PORT[kind]) != disposable_db.PORT[kind] or disposable_db.has(kind, existing + out):
            continue
        entry = disposable_db.service(kind, m.group("host"), unquote(m.group("user") or ""), unquote(m.group("pw") or ""),
                                      m.group("db") if kind != "redis" and m.group("db") else "")
        if entry:
            out.append(entry)
    return out
