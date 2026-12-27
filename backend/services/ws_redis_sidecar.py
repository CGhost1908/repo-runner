"""Fix #871: calisma alani uyesi (arka uc paketi) Redis istemcisi bagimliligi bildiriyor -> atilabilir yerel Redis yan servisi.

Kanit (plotwist-app/plotwist, 0162659 gunlugu `:137`): kokte `.env.example` yalniz kok degerlerini tasir; `apps/backend/package.json`
`dependencies` icinde `@fastify/redis` ve `ioredis`, `apps/backend/.env.example` `REDIS_URL=redis://default:redis@127.0.0.1:6379`. Kok
dizin bakildigi icin (`env_loopback_sidecar.env_values(repo_dir)`, `sidecars._infra_for`) Redis yan servisi hic kurulmuyor, arka uc
`Plugin did not start in time: '@fastify/redis'` ile dusuyordu. Yan servisler uygulamadan once hazir beklenir (sidecars.READY_TIMEOUT_S).

Kural (hepsi birden): servis klasoru calisma alani kokudur; hicbir Redis yan servisi yok; bir uyenin `dependencies` alaninda Redis
istemcisi var (devDependencies sayilmaz: test taklitleri); uyenin env ornegi ya YEREL bir REDIS adresi bildiriyor (kullanici/parola ornekten,
yalniz guvenli desene uyuyorsa) ya da hicbir `REDIS*` anahtari bildirmiyor (varsayilan yerel Redis, parolasiz). Uzak/gecersiz adres varsa
hicbir sey kurulmaz. Port yalniz 127.0.0.1'e yayimlanir (`env_loopback`); ucuncu taraf anahtari uydurulmaz.
"""
import json
from pathlib import Path
from typing import Optional

from backend.services.env_loopback_sidecar import REDIS_IMAGE, REDIS_PORT, _redis, env_values
from backend.services.stack_info import read_text_any

REDIS_CLIENTS = frozenset({"redis", "ioredis", "@fastify/redis", "@redis/client", "@node-redis/client"})
_TAKEN = ("redis", "valkey", "keydb")


def _deps(pkg: Path) -> dict:
    try:
        data = json.loads(read_text_any(pkg))
    except (OSError, ValueError, TypeError):
        return {}
    deps = data.get("dependencies") if isinstance(data, dict) else None
    return deps if isinstance(deps, dict) else {}


def services(repo_dir: Path, existing: list[dict]) -> list[dict]:
    """`sidecars.infra_services` ile ayni bicimde en cok bir Redis girdisi; kosul yoksa []."""
    if any(k in str(s.get("image", "")) for s in existing for k in _TAKEN):
        return []
    from backend.services.detector_node import _workspace_package_jsons, _ws_root
    root = repo_dir.resolve()
    ws = _ws_root(root)
    if ws is None or ws.resolve() != root:
        return []
    for pkg in sorted(_workspace_package_jsons(root)):
        member = pkg.parent.resolve()
        if member == root or not REDIS_CLIENTS & set(_deps(pkg)):
            continue
        env = env_values(member)
        entry = _entry(env)
        if entry is not None:
            return [entry]
    return []


def _entry(env: dict[str, str]) -> Optional[dict]:
    if any(k.upper().startswith("REDIS") for k in env):
        rd = _redis(env)  # uzak/gecersiz adres: None
        if rd is None:
            return None
    else:
        rd = {"pw": None, "port": REDIS_PORT}
    cmd = ["redis-server", "--requirepass", rd["pw"]] if rd["pw"] else []
    return {"name": "redis", "image": REDIS_IMAGE, "env": [], "auth_defaults": [], "command": cmd, "env_loopback": True,
            "ports": [rd["port"]], "port_pairs": [(rd["port"], REDIS_PORT)]}
