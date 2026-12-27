"""Fix #411: on yuz betigi yerel bir porta baglaniyorsa ve o portu deponun KENDI arka ucu yayimliyorsa ikisi birlikte acilir.

Kanit (euanwm/OpenWeightlifting, 6c868ad.log): `frontend/package.json` `dev` = `API=http://localhost:8080 next dev
--turbo`; yalniz on yuz baslatildi, `[cause]: [AggregateError: ] { code: 'ECONNREFUSED' }` ve `GET / 500`.
docker-compose.yml `backend` servisi `build: ./backend`, `ports: 8080:8080`; klasorde Go/gin sunucusu var, gizli deger
istemiyor. Kok klasorde calistirilabilir bir isaret olmadigi icin algilayici yalniz `frontend/`i goruyordu.

Iki bagimsiz isaret birlikte aranir: betikteki `localhost:P` ve P'yi yayimlayan, yerel bir klasorden derlenen TEK compose
servisi. Arka uc komutu deponun Dockerfile'indan degil, mevcut dil planindan (analyze_polyglot) gelir.
"""
import json
import re
from pathlib import Path
from typing import Optional

import yaml

from backend.services.sidecars import COMPOSE_FILES
from backend.services.stack_info import read_text_any

_LOCAL_URL = re.compile(r"https?://(?:localhost|127\.0\.0\.1):(\d{2,5})\b")
_RUN_SCRIPT = re.compile(r"\b(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?(dev|start|serve)\b")


def _script_ports(pkg_dir: Path, run_command: str) -> set[int]:
    m = _RUN_SCRIPT.search(run_command or "")
    try:
        scripts = json.loads(read_text_any(pkg_dir / "package.json")).get("scripts") or {}
    except (OSError, ValueError, AttributeError):
        return set()
    body = scripts.get(m.group(1)) if m and isinstance(scripts, dict) else None
    return {int(p) for p in _LOCAL_URL.findall(body)} if isinstance(body, str) else set()


_URL = r"""['"`]https?://(?:localhost|127\.0\.0\.1):(\d{2,5})\b"""
_NUXT_API = re.compile(r"\b\w*api\w*\s*:\s*" + _URL, re.I)  # runtimeConfig: apiBase: 'http://localhost:P/api'
_VITE_TARGET = re.compile(r"\btarget\s*:\s*" + _URL)  # server.proxy: {'/api': {target: 'http://localhost:P'}}
_ENV_API = re.compile(r"^\s*(?:export\s+)?\w*API\w*\s*=\s*[\"']?https?://(?:localhost|127\.0\.0\.1):(\d{2,5})\b", re.M)
_CONFIG_NAMES = ("ts", "js", "mjs", "cjs", "mts", "cts")


def _config_ports(fe_dir: Path) -> set[int]:
    """Fix #916a: on yuz klasorunun cerceve yapilandirmasindaki API adresi (nuxt runtimeConfig, vite proxy, .env.example)."""
    found: set[int] = set()
    for ext in _CONFIG_NAMES:
        for name, needle, pattern in (("nuxt.config", "runtimeConfig", _NUXT_API), ("vite.config", "proxy", _VITE_TARGET)):
            try:
                text = read_text_any(fe_dir / f"{name}.{ext}")
            except OSError:
                continue
            if needle in text:
                found |= {int(p) for p in pattern.findall(text)}
    try:
        found |= {int(p) for p in _ENV_API.findall(read_text_any(fe_dir / ".env.example"))}
    except OSError:
        pass
    return found


def _published_ports(service: dict) -> set[int]:
    """`"8080:8080"`, `"127.0.0.1:8080:80"` ya da `{published: 8080}`; degiskenli yazim sayilmaz."""
    found = set()
    for entry in service.get("ports") or []:
        host = entry.get("published") if isinstance(entry, dict) else str(entry).split("/")[0].split(":")[-2:][0]
        if str(host).isdigit():
            found.add(int(host))
    return found


def _built_dir(repo_dir: Path, service: dict) -> Optional[Path]:
    build = service.get("build")
    context = build.get("context") if isinstance(build, dict) else build
    if not isinstance(context, str) or "$" in context or "://" in context:
        return None
    path = (repo_dir / context).resolve()
    root = repo_dir.resolve()
    return path if path != root and path.is_relative_to(root) and path.is_dir() else None


def sibling_backend_service(repo_dir: Path, frontend: dict) -> Optional[dict]:
    """On yuzun bagli oldugu yerel arka ucun servis kaydi; isaretlerden biri eksikse ya da belirsizse None."""
    fe_dir = (repo_dir / str(frontend.get("working_dir") or ".")).resolve()
    ports = (_script_ports(fe_dir, str(frontend.get("run_command") or "")) | _config_ports(fe_dir)) - {frontend.get("port")}
    compose = next((repo_dir / f for f in COMPOSE_FILES if (repo_dir / f).is_file()), None)
    if len(ports) != 1 or compose is None:
        return None
    try:
        services = (yaml.safe_load(read_text_any(compose)) or {}).get("services")
    except (OSError, yaml.YAMLError, AttributeError):
        return None
    port = next(iter(ports))
    dirs = {d for s in (services or {}).values() if isinstance(s, dict) and port in _published_ports(s)
            and (d := _built_dir(repo_dir, s)) and d != fe_dir}
    if len(dirs) != 1:
        return None
    from backend.services.polyglot import analyze_polyglot
    backend_dir = dirs.pop()
    stack = analyze_polyglot(backend_dir, port, [], [])
    if stack is None or stack.framework == "dockerfile" or not stack.services or not stack.run_command:
        return None
    rel = backend_dir.relative_to(repo_dir.resolve()).as_posix()
    return {**stack.services[0], "id": "backend", "role": "backend", "working_dir": rel, "port": port, "enabled": True,
            "note": f"Fix #411: ön yüz betiği localhost:{port} adresine bağlanıyor; {compose.name} bu portu '{rel}' "
                    "klasöründen yayımlıyor, arka uç ön yüzle birlikte açılır."}
