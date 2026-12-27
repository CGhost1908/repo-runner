"""Fix #894: kok 404 donen "basari"da uygulamanin KENDI bildirdigi rotayi da sorar (yalniz kanit; olcut degismez).

Kok 404, API-yalniz uygulamada normaldir; ama baska hicbir uctan 200 olculmediginde "uygulama calisiyor" kaniti zayiftir
(leftovers 10cw: clipboardwire, nerimity-server, series-v2, rim-server, cosy, kuroshiro). Rotalar repo adindan ya da sabit
yoldan degil, KAYNAKTAN cikarilir:
  1. cerceve sinyali: Spring actuator bagimliligi varsa `<taban yol>/actuator/health` (taban yol application.properties'ten);
  2. kaynakta yazili saglik ucu (`"/healthz"`, `@Controller('health')` ...);
  3. kaynakta yazili ilk statik GET rotasi (Express/Gin/axum/actix/Spring).
Yalniz yayimladigimiz port ve 127.0.0.1 sorulur. Sonuc `alt_route` alanina ve tek log satirina yazilir; `root_status` ve
basari karari degismez.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Optional

import httpx

MAX_ROUTES = 4
MAX_FILES = 600
MAX_BYTES = 400_000
TIMEOUT_S = 10
SKIP_DIRS = {"node_modules", ".git", "target", "vendor", "dist", "build", "test", "tests", "__tests__", "spec", "docs",
             "examples", "example", "testdata", ".venv", "venv", "migrations"}
SOURCE_EXT = {".rs", ".go", ".ts", ".js", ".mjs", ".java", ".kt", ".py", ".rb", ".php", ".cs"}
BUILD_FILES = ("pom.xml", "build.gradle", "build.gradle.kts")

_HEALTH_LITERAL = re.compile(r"""["'`](/(?:healthz?|livez|readyz|health/(?:live|ready)|ping))["'`]""")
_NEST_HEALTH = re.compile(r"""@Controller\(\s*["']/?([A-Za-z0-9_\-/]*health[A-Za-z0-9_\-]*)["']\s*\)""")
_STATIC_GET = [
    re.compile(r"""\b(?:app|router|server)\.get\(\s*["'](/[\w\-./]*)["']"""),                   # Express
    re.compile(r"""\b(?:app|router)\.use\(\s*["'](/[\w\-./]*)["']\s*,\s*(?:async\s*)?\("""),    # Express, satir ici islev
    re.compile(r"""\.GET\(\s*"(/[\w\-./]*)\""""),                                                # Gin/Echo
    re.compile(r"""\.route\(\s*"(/[\w\-./]*)"\s*,\s*(?:axum::routing::)?get\("""),               # axum
    re.compile(r"""#\[get\(\s*"(/[\w\-./]*)"\s*\)\]"""),                                          # actix
    re.compile(r"""@GetMapping\(\s*(?:value\s*=\s*)?"(/[\w\-./]*)\""""),                         # Spring
]
_PROP = re.compile(r"^\s*([\w.\-]+)\s*[=:]\s*(.+?)\s*$")


def _files(root: Path, suffixes: set[str]) -> list[Path]:
    out: list[Path] = []
    stack = [root]
    while stack and len(out) < MAX_FILES:
        d = stack.pop()
        try:
            entries = sorted(d.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for p in entries:
            if p.is_dir():
                if p.name not in SKIP_DIRS and not p.name.startswith("."):
                    stack.append(p)
            elif p.suffix in suffixes and p.stat().st_size <= MAX_BYTES:
                out.append(p)
    return sorted(out, key=lambda p: (len(p.relative_to(root).parts), p.as_posix()))


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _base_path(module: Path) -> str:
    """Spring taban yolu (`spring.webflux.base-path`, `server.servlet.context-path`); `${spring.application.name}` ayni dosyadan."""
    props = module / "src" / "main" / "resources" / "application.properties"
    values = {m.group(1): m.group(2) for ln in _read(props).splitlines() if (m := _PROP.match(ln))}
    for key in ("spring.webflux.base-path", "server.servlet.context-path", "spring.mvc.servlet.path"):
        if raw := values.get(key):
            raw = re.sub(r"\$\{([\w.\-]+)\}", lambda m: values.get(m.group(1), m.group(0)), raw)
            if "${" not in raw:
                return "/" + raw.strip("/") if raw.strip("/") else ""
    return ""


def _actuator_routes(root: Path) -> list[str]:
    out: list[str] = []
    stack = [(root, 0)]
    while stack:
        d, depth = stack.pop()
        for name in BUILD_FILES:
            if "spring-boot-starter-actuator" in _read(d / name):
                out.append(f"{_base_path(d)}/actuator/health")
        if depth < 3:
            try:
                subs = sorted(p for p in d.iterdir() if p.is_dir() and p.name not in SKIP_DIRS and not p.name.startswith("."))
            except OSError:
                continue
            stack.extend((p, depth + 1) for p in reversed(subs))
    return out


def declared_routes(repo_dir: Path) -> list[str]:
    """Sirayla: actuator (cerceve sinyali), kaynakta yazili saglik uclari, ilk statik GET. Yinelenmez, en cok MAX_ROUTES."""
    routes: list[str] = _actuator_routes(repo_dir)
    health: list[str] = []
    static: list[str] = []
    for f in _files(repo_dir, SOURCE_EXT):
        text = _read(f)
        health += [m.group(1) for m in _HEALTH_LITERAL.finditer(text)]
        health += ["/" + m.group(1).strip("/") for m in _NEST_HEALTH.finditer(text)]
        if not static:
            for rx in _STATIC_GET:
                if m := rx.search(text):
                    static.append(m.group(1))
                    break
    seen: set[str] = set()
    out: list[str] = []
    for r in [*routes, *health, *static]:
        if r not in seen and r != "/":
            seen.add(r)
            out.append(r)
    return out[:MAX_ROUTES]


def _ask(port: int, route: str, get: Callable) -> Optional[int]:
    """127.0.0.1 uzerinde http, yanit yoksa (yalniz TLS konusan sunucu) https."""
    for scheme in ("http", "https"):
        try:
            return get(f"{scheme}://127.0.0.1:{port}{route}", timeout=TIMEOUT_S, verify=False).status_code
        except httpx.HTTPError:
            continue
    return None


def alt_route_evidence(repo_dir: Optional[str], roots: dict, published: set, get: Callable = httpx.get) -> tuple[dict, list[str]]:
    """Kok 404 olan yayimlanmis her port icin (kanit alani, log satirlari). Kok 404 degilse ya da rota yoksa ([] ve {}): davranis ayni."""
    ports = [int(p) for p, code in roots.items() if code == 404 and p.isdigit() and int(p) in published]
    if not ports or not repo_dir or not Path(repo_dir).is_dir():
        return {}, []
    routes = declared_routes(Path(repo_dir))
    if not routes:
        return {}, []
    field: dict = {}
    lines: list[str] = []
    for port in ports:
        first: Optional[tuple[str, Optional[int]]] = None
        for route in routes:
            code = _ask(port, route, get)
            first = first or (route, code)
            if code is not None and code < 400:
                first = (route, code)
                break
        route, code = first
        field[str(port)] = {"route": route, "status": code}
        lines.append(f"[HEALTH] root 404 -> {route} -> {code if code is not None else 'yanıt yok'}")
    return field, lines
