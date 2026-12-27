"""Fix #790: arka uc ayakta, kok adres 404 ve web arayuzu deponun KOKUNDEKI package.json -> o da acilir.

Kanit (Koimsurai/sora-to-ki 658a627): Cargo.toml calisma alani `backend/`i baslatti, kok 404; asil arayuz kokteki TanStack Start
uygulamasi (`dev` = `vp dev --port 13998`) hic baslatilmadi. Algilama Rust'i secince kokteki package.json'a bakmiyor, #555 de yalniz
adi arayuz olan alt klasorleri ariyor ve kok klasoru ozellikle disliyordu.
Kural: calisan servis Node degilse ve kokteki `dev`/`start` betigi dogrudan bir web cercevesini calistiriyorsa. Duz vite icin kokte
index.html aranir: Laravel/Django'da kokteki vite yalniz varlik derler. Calisma alani/arac betikleri (turbo, concurrently) sayilmaz.
"""
import re
from pathlib import Path
from typing import Callable, Optional

from backend.services import companion_frontend
from backend.services.subdir_apps import ALTERNATE_PORT, FRONTEND_PORT

_ENV = r"(?:cross-env(?:-shell)?\s+)?(?:[A-Za-z_]\w*=\S*\s+)*"
_BUNDLER = re.compile(rf"^\s*{_ENV}(?:vite|vp|parcel)(?=\s|$)")
_FRAMEWORK = re.compile(rf"^\s*{_ENV}(?:next|nuxt|nuxi|astro|remix|react-router|react-scripts|ng|vue-cli-service)(?=\s|$)")
# Bunlar vite uzerinde calisir ve sayfayi index.html olmadan kendileri uretir
_PAGE_DEPS = {"@tanstack/react-start", "@tanstack/solid-start", "@sveltejs/kit", "@remix-run/dev", "@react-router/dev", "@solidjs/start"}
_NODE = re.compile(r"\b(?:npm|npx|pnpm|yarn|bun|node)\b")
# Kapsayicidaki arayuz arka ucu 127.0.0.1:<N>'de arar; ayni kapsayicida node iletici (#559 kalibi). Tirnak ve dolar icermez.
_FORWARD = ("require(/net/.source).createServer(c=>{const s=require(/net/.source).connect(%d,/host.docker.internal/.source);"
            "c.on(/error/.source,()=>s.destroy());s.on(/error/.source,()=>c.destroy());c.pipe(s).pipe(c)}).listen(%d)")


def is_ui(repo_dir: Path) -> bool:
    if not companion_frontend._is_web_package(repo_dir):
        return False
    package = companion_frontend._package(repo_dir)
    scripts = package.get("scripts") or {}
    script = next((str(scripts[name]) for name in ("dev", "start", "serve") if scripts.get(name)), "")
    if _FRAMEWORK.search(script):
        return True
    deps = {*(package.get("dependencies") or {}), *(package.get("devDependencies") or {})}
    return bool(_BUNDLER.search(script)) and (bool(_PAGE_DEPS & deps) or (repo_dir / "index.html").is_file())


def _with_backend(run: str, expected: Optional[int], port: int) -> str:
    if expected is None or not run.startswith("docker run ") or 'sh -c "' not in run:
        return run
    return run.replace('sh -c "', f"sh -c \"node -e '{_FORWARD % (port, expected)}' & ", 1)


def plan(repo_dir: Path, port: int, analyze: Callable, analyze_root: Callable) -> Optional["companion_frontend.Frontend"]:
    """Kokteki arayuz; calisan uygulama zaten bu package.json ise None."""
    if not is_ui(repo_dir) or _NODE.search(analyze(repo_dir, port).run_command or ""):
        return None
    info = analyze_root(repo_dir, FRONTEND_PORT if port != FRONTEND_PORT else ALTERNATE_PORT)
    service = next((s for s in info.services or [] if s.get("run_command")), None)
    if service is None or service["port"] == port:
        return None
    expected = companion_frontend.expected_backend_port(repo_dir, repo_dir, service["port"])
    return companion_frontend.Frontend(repo_dir, ".", service.get("install_command"),
                                       _with_backend(service["run_command"], expected, port), service["port"], expected)
