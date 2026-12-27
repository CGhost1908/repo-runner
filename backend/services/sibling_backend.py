"""Fix #411: on yuz betigi yerel bir porta baglaniyorsa ve o portu deponun KENDI arka ucu yayimliyorsa ikisi birlikte acilir.

Kanit (euanwm/OpenWeightlifting, 6c868ad.log): `frontend/package.json` `dev` = `API=http://localhost:8080 next dev
--turbo`; yalniz on yuz baslatildi, `[cause]: [AggregateError: ] { code: 'ECONNREFUSED' }` ve `GET / 500`.
docker-compose.yml `backend` servisi `build: ./backend`, `ports: 8080:8080`; klasorde Go/gin sunucusu var, gizli deger
istemiyor. Kok klasorde calistirilabilir bir isaret olmadigi icin algilayici yalniz `frontend/`i goruyordu.

Iki bagimsiz isaret birlikte aranir: betikteki `localhost:P` ve P'yi yayimlayan, yerel bir klasorden derlenen TEK compose
servisi. Arka uc komutu deponun Dockerfile'indan degil, mevcut dil planindan (analyze_polyglot) gelir.
"""
import json
import os
import re
from pathlib import Path
from typing import Optional

import yaml

from backend.services.go_server_signal import LISTENS, delegates_to_listener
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


_GO_PORT_ENV = re.compile(r"^\s*(?:export\s+)?(?:PORT|\w*HTTP\w*|LISTEN\w*|ADDR)\s*=\s*[\"']?(?:[\w.\[\]:-]*:)?(\d{2,5})\s*[\"']?\s*$", re.M)
_SKIP_DIRS = {"node_modules", ".git", "vendor", "dist", "build", "target", ".venv"}


def _go_modules(repo_dir: Path, limit: int = 3) -> list[Path]:
    """Depo icindeki go.mod klasorleri (en cok `limit` derinlik; bagimlilik ve uretim klasorleri atlanir)."""
    root, found = repo_dir.resolve(), []
    for cur, dirs, files in os.walk(root):
        depth = len(Path(cur).relative_to(root).parts)
        dirs[:] = [] if depth >= limit else sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith("."))
        if "go.mod" in files:
            found.append(Path(cur))
    return found


def _go_http_backend(repo_dir: Path, fe_dir: Path, port: int) -> Optional[Path]:
    """Fix #916b: tek Go modulu, `cmd/<ad>/main.go`lardan yalniz biri HTTP dinliyor ve varsayilan portu P ise o modulun klasoru."""
    modules = [m for m in _go_modules(repo_dir) if m != fe_dir and not m.is_relative_to(fe_dir)]
    if len(modules) != 1:
        return None
    module = modules[0]
    from backend.services.polyglot import _go_module_path, _go_target_listen_port
    mod_path = _go_module_path(module)
    servers = []
    for main in sorted(module.glob("cmd/*/main.go")):
        try:
            text = read_text_any(main)
        except OSError:
            continue
        if LISTENS.search(text) or delegates_to_listener(text, mod_path, main.parent):
            servers.append(main.parent)
    if len(servers) != 1:
        return None
    ports = set()
    if (listen := _go_target_listen_port(module, servers[0].relative_to(module).as_posix())) is not None:
        ports.add(listen)
    try:
        ports |= {int(p) for p in _GO_PORT_ENV.findall(read_text_any(module / ".env.example"))}
    except OSError:
        pass
    return module if port in ports else None


def _compose_backend_dir(repo_dir: Path, fe_dir: Path, port: int) -> Optional[Path]:
    compose = next((repo_dir / f for f in COMPOSE_FILES if (repo_dir / f).is_file()), None)
    if compose is None:
        return None
    try:
        services = (yaml.safe_load(read_text_any(compose)) or {}).get("services")
    except (OSError, yaml.YAMLError, AttributeError):
        return None
    dirs = {d for s in (services or {}).values() if isinstance(s, dict) and port in _published_ports(s)
            and (d := _built_dir(repo_dir, s)) and d != fe_dir}
    return next(iter(dirs)) if len(dirs) == 1 else None


def sibling_backend_service(repo_dir: Path, frontend: dict) -> Optional[dict]:
    """On yuzun bagli oldugu yerel arka ucun servis kaydi; isaretlerden biri eksikse ya da belirsizse None."""
    fe_dir = (repo_dir / str(frontend.get("working_dir") or ".")).resolve()
    ports = (_script_ports(fe_dir, str(frontend.get("run_command") or "")) | _config_ports(fe_dir)) - {frontend.get("port")}
    if len(ports) != 1:
        return None
    port = next(iter(ports))
    backend_dir = _compose_backend_dir(repo_dir, fe_dir, port)
    via_go = backend_dir is None
    if via_go:  # Fix #916b: compose P'yi yerel build ile yayimlamiyor; yedek yol tek HTTP dinleyen Go modulu
        backend_dir = _go_http_backend(repo_dir, fe_dir, port)
    if backend_dir is None:
        return None
    from backend.services.polyglot import analyze_polyglot
    stack = analyze_polyglot(backend_dir, port, [], [])
    if stack is None or stack.framework == "dockerfile" or not stack.services or not stack.run_command:
        return None
    rel = backend_dir.relative_to(repo_dir.resolve()).as_posix()
    if via_go:
        note = (f"Fix #916b: ön yüz localhost:{port} adresine bağlanıyor; '{rel}' tek Go modülü ve HTTP'yi yalnız "
                "bir cmd paketi dinliyor, arka uç ön yüzle birlikte açılır (deponun kendi göç/tohum paketleri varsa API'den önce Fix #917 ile çalışır).")
    else:
        note = (f"Fix #411: ön yüz betiği localhost:{port} adresine bağlanıyor; {_compose_name(repo_dir)} bu portu "
                f"'{rel}' klasöründen yayımlıyor, arka uç ön yüzle birlikte açılır.")
    return {**stack.services[0], "id": "backend", "role": "backend", "working_dir": rel, "port": port, "enabled": True,
            "note": note}


def _compose_name(repo_dir: Path) -> str:
    return next(f for f in COMPOSE_FILES if (repo_dir / f).is_file())
