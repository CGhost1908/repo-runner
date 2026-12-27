"""Fix #555: arka uc ayakta ama kok adresi 404 -> deponun ayri klasordeki web arayuzu de acilir.

Kanit: CaviraOSS/PageLM (frontend/), DanielSarmiento04/kairos-rs (frontend/kairos-ui), YEDASAVG/Stratum (dashboard/),
ciliverse/cilikube (web/), myccarl/ai-shortVideo-pipeline (sl-vue/), roshan-raj/Alumni-Connect (web/),
emonney/QuickApp (quickapp.client/): yalniz API baslatildi, "basari" yazildi, kullanici 404 gordu. Algilama aninda ikinci
servis eklemek tek servisli yeniden denemeleri kapatacagi icin arayuz, arka uc saglikli olduktan SONRA eklenir;
acilamazsa yalniz uyari yazilir, arka ucun basarisi bozulmaz.

Arayuz arka ucu deponun yazdigi sabit yerel portta arar (vite proxy, proxy.conf.json, .env.example); o port
127.0.0.1 uzerinde arka ucun gercek portuna iletilir. Yalniz yerel adrese baglanilir, yeni bir erisim acilmaz.
"""
import asyncio
import json
import re
from pathlib import Path
from typing import Awaitable, Callable, NamedTuple, Optional

import httpx

from backend.services import command_risk
from backend.services.stack_info import read_text_any
from backend.services.subdir_apps import ALTERNATE_PORT, FRONTEND_PORT, FRONTEND_WORDS, candidate_dirs, role_of

_WEB_DEPS = {"vite", "next", "nuxt", "react-scripts", "@angular/cli", "@angular/build", "@vue/cli-service", "astro",
             "@sveltejs/kit", "@remix-run/dev", "@react-router/dev", "parcel"}
_NOT_WEB_DEPS = {"electron", "electron-vite", "react-native", "expo", "@tauri-apps/cli", "@capacitor/core", "vitepress"}
_UI_WORDS = FRONTEND_WORDS | {"dashboard", "console", "admin", "portal"}
_LOCAL = re.compile(r"(?:https?|wss?)://(?:localhost|127\.0\.0\.1|0\.0\.0\.0):(\d{2,5})\b")
# Once vekil (proxy) ayari, sonra env ornegi: ilk tek anlamli port arka ucundur
_PORT_SOURCES = (("vite.config.*", "next.config.*", "nuxt.config.*", "vue.config.*", "proxy.conf.*", "src/proxy.conf.*",
                  "src/setupProxy.*", "svelte.config.*"), (".env.development", ".env.example", ".env.local.example", ".env"))
_API_KEY = re.compile(r"^\s*(?:export\s+)?(?:\w+_)?(?:API|BACKEND|SERVER)(?:_\w+)?\s*=\s*[\"']?(\S+)", re.M)
UI_HEALTH_S = 180.0
UI_IDLE_S = 60.0  # Fix #691: son kurulum/derleme satiri bundan eskiyse arayuz beklemesi uzamaz
# Fix #740: arka uc acildi, sira arayuzde; deneme dongusu bu satiri gorunce arayuz suresi boyunca kosuyu kesmez
UI_WAIT_MARKER = "[UI] Arka uç açık; arayüz bekleniyor"
_COMMENT = re.compile(r"^\s*(?://|#|\*).*$", re.M)


class Frontend(NamedTuple):
    path: Path
    rel: str
    install: Optional[str]
    run: str
    port: int
    backend_port: Optional[int]


class Tools(NamedTuple):
    """Hattin zaten kullandigi islevler (routes.py verir; testte sahtesi konur)."""
    analyze: Callable
    install: Callable[[Path, str], Awaitable[bool]]
    launch: Callable[["Frontend", dict], Awaitable[None]]
    wait: Callable[["Frontend"], Awaitable[tuple[bool, int]]]
    stopped: Callable[[], bool]
    log: Callable[[str], None]
    analyze_root: Optional[Callable] = None  # Fix #790: yalniz kokteki package.json'u inceler


def _package(path: Path) -> dict:
    try:
        data = json.loads(read_text_any(path / "package.json"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _is_web_package(path: Path) -> bool:
    data = _package(path)
    deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
    scripts = data.get("scripts") or {}
    return bool(_WEB_DEPS & set(deps)) and not _NOT_WEB_DEPS & set(deps) and bool({"dev", "start", "serve"} & set(scripts))


def _is_ui_dir(path: Path) -> bool:
    return role_of(path.name) == "frontend" or bool(set(re.split(r"[-_. ]+", path.name.lower())) & _UI_WORDS)


def find_dir(repo_dir: Path, backend_dir: Path) -> Optional[Path]:
    """Adiyla arayuz oldugu anlasilan TEK web paketi; `frontend/<ad>` gibi bir alt seviye de bakilir."""
    nested = [d for top in repo_dir.iterdir() if top.is_dir() and _is_ui_dir(top) and not (top / "package.json").is_file()
              for d in top.iterdir() if (d / "package.json").is_file()]
    named = [d for d in candidate_dirs(repo_dir) if _is_ui_dir(d)]
    found = {d.resolve() for d in (*named, *nested) if _is_web_package(d)} - {backend_dir.resolve(), repo_dir.resolve()}
    return found.pop() if len(found) == 1 else None


def expected_backend_port(ui_dir: Path, repo_dir: Path, own_port: int) -> Optional[int]:
    """Arayuzun arka ucu aradigi yerel port; birden cok aday varsa None."""
    for patterns in _PORT_SOURCES:
        ports: set[int] = set()
        for directory in dict.fromkeys((ui_dir, repo_dir)):
            for path in (p for pattern in patterns for p in directory.glob(pattern) if p.is_file()):
                text = _COMMENT.sub("", read_text_any(path))
                if path.name.startswith(".env"):  # LITELLM_BASE_URL=localhost:4000 gibi baska hizmetler sayilmaz
                    text = "\n".join(_API_KEY.findall(text))
                ports |= {int(p) for p in _LOCAL.findall(text)}
            if ports:
                break
        ports -= {own_port}
        if len(ports) == 1:
            return ports.pop()
        if ports:
            return None
    return None


def _run_command(ui_dir: Path, run: str, port: int) -> str:
    """Angular + ASP.NET sablonunun `prestart`'i ana makinede gelistirme sertifikasi uretir; sertifikasiz `ng serve` yeter."""
    if "aspnetcore-https" in str((_package(ui_dir).get("scripts") or {}).get("prestart", "")):
        return f"npx ng serve --host 0.0.0.0 --port {port}"
    return run


def plan(repo_dir: Path, backend_dir: Path, port: int, analyze: Callable) -> Optional[Frontend]:
    ui_dir = find_dir(repo_dir, backend_dir)
    if ui_dir is None:
        return None
    web_port = FRONTEND_PORT if port != FRONTEND_PORT else ALTERNATE_PORT
    info = analyze(ui_dir, web_port)
    service = next((s for s in info.services or [] if s.get("run_command")), {})
    run = service.get("run_command") or info.run_command
    own_port = service.get("port") or info.port or web_port
    if not run or own_port == port or str(service.get("working_dir") or ".") != ".":
        return None
    return Frontend(ui_dir, ui_dir.relative_to(repo_dir.resolve()).as_posix(), service.get("install_command") or
                    info.install_command, _run_command(ui_dir, run, own_port), own_port,
                    expected_backend_port(ui_dir, repo_dir, own_port))


async def root_is_missing(port: int) -> bool:
    """Kok adres 404 mu; yanit yoksa ya da baska kodsa False (calisan arayuze dokunulmaz)."""
    async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
        for host in ("127.0.0.1", "localhost"):
            try:
                return (await client.get(f"http://{host}:{port}/", headers={"Accept": "text/html"})).status_code == 404
            except httpx.HTTPError:
                continue
    return False


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (OSError, asyncio.CancelledError):
        pass
    finally:
        writer.close()


async def forward(listen_port: int, target_port: int) -> Optional[asyncio.AbstractServer]:
    """127.0.0.1:listen_port -> 127.0.0.1:target_port; port doluysa None."""
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            up_reader, up_writer = await asyncio.open_connection("127.0.0.1", target_port)
        except OSError:
            writer.close()
            return
        await asyncio.gather(_pipe(reader, up_writer), _pipe(up_reader, writer))

    try:
        return await asyncio.start_server(handle, "127.0.0.1", listen_port)
    except OSError:
        return None


async def _close_when_stopped(server: asyncio.AbstractServer, stopped: Callable[[], bool]) -> None:
    while not stopped():
        await asyncio.sleep(1.0)
    server.close()


async def bridge(expected: Optional[int], port: int, stopped: Callable[[], bool], log: Callable[[str], None]) -> None:
    """Arayuzun aradigi `expected` portunu kosu bitene kadar arka ucun gercek portuna iletir."""
    from backend.services import late_health
    if expected is None or expected == port:
        return
    server = await forward(expected, port)
    if server is None:
        log(f"[UYARI] Arayüz arka ucu :{expected} portunda arıyor ama o port dolu; istekleri başarısız olabilir.")
        return
    late_health.start(_close_when_stopped(server, stopped))
    log(f"[UI] Arayüz arka ucu :{expected} portunda arıyor; 127.0.0.1:{expected} -> :{port} iletiliyor.")


async def attach(run: dict, repo_dir: Path, backend_dir: Path, port: int, approved: Optional[str], tools: Tools) -> bool:
    """Gerekiyorsa arayuzu acar ve kosu kaydina ekler. Hicbir hata arka ucun basarisini bozmaz."""
    try:
        from backend.services import companion_root
        own_folder = await asyncio.to_thread(find_dir, repo_dir, backend_dir) is not None
        if len(run.get("services") or []) > 1 or not (own_folder or tools.analyze_root and companion_root.is_ui(repo_dir)):
            return False
        if not await root_is_missing(port):
            return False
        if own_folder:
            ui = await asyncio.to_thread(plan, repo_dir, backend_dir, port, tools.analyze)
        else:  # Fix #790
            ui = await asyncio.to_thread(companion_root.plan, repo_dir, port, tools.analyze, tools.analyze_root)
        if ui is None:
            return False
        if command_risk.gate([ui.install, ui.run], approved):
            tools.log(f"[UYARI] '{ui.rel}' arayüzünün komutu onay gerektiriyor; yalnız arka uç açıldı.")
            return False
        return await _open(run, ui, port, tools)
    except Exception as exc:  # arka uc zaten calisiyor
        tools.log(f"[UYARI] Web arayüzü açılamadı, arka uç çalışmaya devam ediyor: {exc}")
        return False


async def _open(run: dict, ui: Frontend, port: int, tools: Tools) -> bool:
    where = "depo kökünde (package.json)" if ui.rel == "." else f"ayrı klasörde: '{ui.rel}'"
    tools.log(f"[UI] Kök adres 404 veriyor; web arayüzü {where}. Kuruluyor ve başlatılıyor "
              f"(Fix {'#790' if ui.rel == '.' else '#555'}).")
    if ui.install and not await tools.install(ui.path, ui.install):
        tools.log(f"[UYARI] '{ui.rel}' arayüzünün bağımlılıkları kurulamadı; yalnız arka uç açık.")
        return False
    if tools.stopped():
        return False
    await bridge(ui.backend_port, port, tools.stopped, tools.log)
    # ASP.NET + SPA sablonlarinin vekil ayari hedefi bu degiskenden okur (emonney/QuickApp proxy.conf.js)
    await tools.launch(ui, {"ASPNETCORE_URLS": f"http://127.0.0.1:{port}"})
    healthy, live_port = await tools.wait(ui)
    if not healthy:
        tools.log(f"[UYARI] '{ui.rel}' arayüzü :{ui.port} portunda yanıt vermedi; yalnız arka uç açık.")
        return False
    service = {"id": "frontend", "role": "frontend", "name": f"Web UI ({ui.rel})", "working_dir": ui.rel, "framework": "node",
               "install_command": ui.install, "run_command": ui.run, "port": live_port, "enabled": True}
    run["services"] = [*(run.get("services") or []), service]
    run["ports"] = [port, live_port]
    run["open_port"] = live_port
    tools.log(f"[UI] Web arayüzü hazır: http://localhost:{live_port}")
    return True
