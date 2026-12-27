"""Fix #603: cok servisli kosuda arayuz, arka ucu gercek adresinde bulur.

Kanit: yfge/ai-video-studio (63cc551, "basari"). Arka uc :8301'de acildi; `src/utils/api/client.ts` adresi yalniz
`process.env.NEXT_PUBLIC_API_URL || ""`den okuyor, README `NEXT_PUBLIC_API_URL=http://localhost:8000` verilmesini istiyor.
Degisken hic verilmedigi icin istekler arayuzun kendisine gidiyordu: sayfa acilir, veri gelmez. TruePPM/trueppm'de arayuz
(vite proxy) arka ucu sabit :8000'de ariyor. Monamoxie/metton-app: `.env` `API_BASE_URL=http://nginx:80/api/v1`.

  * `frontend_env`: belgenin tarayici degiskeni (kaynakta okunan, .env'de olmayan) ve compose servis adini gosteren API
    adresi, bu kosudaki arka ucun portuyla verilir. Adresin yolu korunur, baska deger uydurulmaz.
  * `connect`: arayuzun aradigi sabit yerel port 127.0.0.1'de arka ucun gercek portuna iletilir (companion_frontend #555).
"""
import re
from pathlib import Path
from typing import Callable, Iterable

from backend.services import companion_frontend, compose_full_env, compose_native_env, sidecars
from backend.services.stack_info import iter_repo_files, read_text_any

_PUBLIC = r"(?:NEXT_PUBLIC|NUXT_PUBLIC|EXPO_PUBLIC|PUBLIC|VITE|REACT_APP|VUE_APP|GATSBY)_"
_DOC_LINE = re.compile(rf"^\s*(?:[-*$]\s+)?(?:export\s+)?({_PUBLIC}\w+)\s*=\s*[\"']?((?:http|ws)://)(?:localhost|127\.0\.0\.1):(\d{{2,5}})"
                       r"(/[^\s\"'`#]*)?", re.M)
_API_NAME = re.compile(r"(?:^|_)(?:API|BACKEND|SERVER)(?:_|$)")
_URL = re.compile(r"((?:http|ws)://)([A-Za-z][\w-]*)(?::\d+)?(/.*)?")
_ENV_FILES = (".env", ".env.development", ".env.local", ".env.development.local")  # sonraki oncekini ezer (Vite, Next)
_SOURCES = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".vue", ".svelte")
_DOCS = ("README.md", "readme.md", "Readme.md")
_MAX_FILES = 1500


def _declared(ui_dir: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for name in _ENV_FILES:
        out.update({k: v for k, v in sidecars.read_dotenv(ui_dir / name).items() if v})
    return out


def _documented(ui_dir: Path, repo_dir: Path, taken: Iterable[str], port: int) -> dict[str, str]:
    """README'deki `NEXT_PUBLIC_API_URL=http://localhost:8000` satirlari; portlar tek olmali ve ad kaynakta okunmali."""
    for folder in dict.fromkeys((ui_dir, repo_dir)):
        path = next((folder / n for n in _DOCS if (folder / n).is_file()), None)
        found = [m for m in _DOC_LINE.findall(read_text_any(path)) if _API_NAME.search(m[0])] if path else []
        found = [m for m in found if m[0] not in taken]
        if not found:
            continue
        if len({m[2] for m in found}) != 1:
            return {}
        text = "\n".join(read_text_any(f) for f in iter_repo_files(ui_dir, _SOURCES, max_files=_MAX_FILES))
        return {name: f"{scheme}localhost:{port}{rest.rstrip('.,;)')}" for name, scheme, _, rest in found
                if re.search(rf"\b{name}\b", text)}
    return {}


def _compose_hosts(repo_dir: Path) -> set[str]:
    """Compose'taki uygulama/vekil servislerinin adlari; veritabani gibi yan servisler sayilmaz."""
    path = compose_native_env.compose_path(repo_dir)
    infra = {str(s["name"]) for s in sidecars.infra_services(repo_dir)}
    return set(map(str, compose_full_env._load(path))) - infra if path else set()


def _has_local_proxy(ui_dir: Path) -> bool:
    """Gelistirme sunucusunun yerel arka uca vekili var: goreli istekler zaten ulasir, dogrudan adres CORS'a takilabilirdi."""
    return any(companion_frontend._LOCAL.search(companion_frontend._COMMENT.sub("", read_text_any(f)))
               for pattern in companion_frontend._PORT_SOURCES[0] for f in ui_dir.glob(pattern) if f.is_file())


def frontend_env(ui_dir: Path, repo_dir: Path, port: int, given: Iterable[str] = (), native: bool = True) -> dict[str, str]:
    """Arayuz surecine verilecek {ad: arka uc adresi}. `given`: acikca verilen adlar (ezilmez)."""
    declared, given = _declared(ui_dir), set(given)
    out = {} if _has_local_proxy(ui_dir) else _documented(ui_dir, repo_dir, {*declared, *given}, port)
    if not native:  # kapsayicida `localhost` arayuzun kendisidir; yalniz tarayicinin okudugu degiskenler verilir
        return out
    urls = {k: m for k, v in declared.items() if k not in given and _API_NAME.search(k) and (m := _URL.fullmatch(v))}
    hosts = _compose_hosts(repo_dir) if urls else set()
    return {**out, **{k: f"{m.group(1)}localhost:{port}{m.group(3) or ''}" for k, m in urls.items() if m.group(2) in hosts}}


async def connect(ui_dir: Path, repo_dir: Path, ui_port: int, wanted_port: int, live_port: int, busy: Iterable[int],
                  stopped: Callable[[], bool], log: Callable[[str], None]) -> None:
    """Arayuzun arka ucu aradigi portlar (depodaki ayar + kosuda verilen port) gercek porta iletilir."""
    expected = companion_frontend.expected_backend_port(ui_dir, repo_dir, ui_port)
    for port in dict.fromkeys((expected, wanted_port)):
        if port is not None and port not in busy:
            await companion_frontend.bridge(port, live_port, stopped, log)
