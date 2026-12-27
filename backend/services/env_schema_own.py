"""Fix #863 (plotwist-app/plotwist 8187493): uygulamanin kendi dogrulama semasi (`@t3-oss/env-nextjs` `createEnv`) eksik
degiskeni reddediyor; sema yalniz kaynakta, gunlukte "expected string, received undefined" var ve `min(32)` yok
(`apps/web/src/env.mjs:7` `SESSION_SECRET: z.string().min(32)`, `:11` `NEXT_PUBLIC_API_URL: z.string()`). Hicbir ornek env
dosyasinda ikisi de yok, bu yuzden #794/#843 (ornek dosya ya da gunluk cumlesi) ve #466 (ornek deger) tutmaz; sayfalar HTTP 500.

Kural (ilk baslatmadan once, kaynak sema okunur):
  * Sema `AD: z.string().min(N)` (N 16..128, zorunlu) dedi ve AD, #794'un dar "uygulamanin kendi sirri" kuralina uyuyorsa
    yerelde N+ uzunlukta rastgele deger uretilir (deger yalniz sureci ortamina gider; dosyaya ve gunluge yazilmaz).
  * Zorunlu duz `*_API_URL` / `*_BACKEND_URL` istemci degiskeni, ayni calisma alanindaki kendi arka uc paketinin
    (`apps|packages|services/{backend,api,server}`, `dev` betigi var) ornek `.env`inde yazili `PORT`undan
    `http://localhost:<PORT>` olarak verilir. Baska bir hizmetin adresi uydurulmaz; arka uc paketi ya da PORT yoksa verilmez.
  * Ucuncu taraf anahtari (TMDB, Stripe ...) ve dis adres ASLA uretilmez; zaten `.optional()` olanlara dokunulmaz.
  * Depoda herhangi bir .env dosyasinda ya da kullanicinin degerlerinde dolu karsiligi varsa hicbir sey verilmez.
Sema dosyasi yoksa ya da hicbir sey uymuyorsa {} doner: davranis eskisiyle ayni.
"""
import json
import re
import secrets
from pathlib import Path
from typing import Iterable

from backend.services import local_secret, sidecars
from backend.services.stack_info import iter_repo_files, read_text_any

_SCHEMA_FILES = frozenset({"env.mjs", "env.js", "env.ts", "env.mts"})
_MIN_SECRET = re.compile(r"(?<![\w$])([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)\s*:\s*z\s*\.string\(\)\s*\.min\((\d{1,3})\)\s*(?=[,}\n])")
_PLAIN_URL = re.compile(r"(?<![\w$])([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*_(?:API|BACKEND)_URL)\s*:\s*z\s*\.string\(\)\s*(?=[,}\n])")
_BACKEND_DIRS = ("apps", "packages", "services")
_BACKEND_NAMES = frozenset({"backend", "api", "server"})
_ENV_FILES = (".env", ".env.local", ".env.development", ".env.development.local", ".env.example")
_MAX_FILES = 1500


def _schemas(repo_dir: Path) -> list[Path]:
    return [p for p in iter_repo_files(repo_dir, (".mjs", ".js", ".ts", ".mts"), max_files=_MAX_FILES)
            if p.name in _SCHEMA_FILES and "createEnv(" in read_text_any(p)]


def _declared(schema: Path, repo_dir: Path) -> dict[str, str]:
    """Sema klasorunden depo kokune kadar her .env dosyasindaki dolu degerler."""
    out: dict[str, str] = {}
    folder = schema.parent
    while True:
        for name in _ENV_FILES:
            out.update({k: v for k, v in sidecars.read_dotenv(folder / name).items() if v})
        if folder == repo_dir or repo_dir not in folder.parents:
            return out
        folder = folder.parent


def _backend_port(repo_dir: Path, ui_package: Path) -> str:
    """Calisma alanindaki kendi arka uc paketinin ornek .env'inde yazili PORT; yoksa ''."""
    if not ((repo_dir / "turbo.json").is_file() or (repo_dir / "pnpm-workspace.yaml").is_file()
            or "workspaces" in read_text_any(repo_dir / "package.json")):
        return ""
    found = []
    for top in _BACKEND_DIRS:
        for pkg in sorted((repo_dir / top).glob("*/package.json")) if (repo_dir / top).is_dir() else []:
            if pkg.parent == ui_package or pkg.parent.name.lower() not in _BACKEND_NAMES:
                continue
            try:
                dev = (json.loads(read_text_any(pkg)).get("scripts") or {}).get("dev")
            except ValueError:
                dev = None
            port = next((v for f in (".env", ".env.example") if (v := sidecars.read_dotenv(pkg.parent / f).get("PORT", ""))), "")
            if dev and port.isdigit() and 1024 <= int(port) <= 65535:
                found.append(port)
    return found[0] if len(set(found)) == 1 else ""


def values(repo_dir: Path, given: Iterable[str] = ()) -> dict[str, str]:
    """{ad: deger} sema zorunlu kildigi, hicbir yerde verilmemis ve yerelde uretilebilir degiskenler icin; yoksa {}."""
    taken = set(given)
    out: dict[str, str] = {}
    for schema in _schemas(repo_dir):
        text, declared = read_text_any(schema), _declared(schema, repo_dir)
        ui_package = next((p for p in (schema.parent, *schema.parents) if (p / "package.json").is_file()), repo_dir)
        for name, size in _MIN_SECRET.findall(text):
            size = int(size)
            if (name not in taken | set(declared) | set(out) and 16 <= size <= local_secret.MAX_BYTES
                    and local_secret._is_own(name, repo_dir) and not local_secret._DATA_KEY.search(name)):
                out[name] = secrets.token_hex((size + 1) // 2)
        for name in _PLAIN_URL.findall(text):
            if name not in taken | set(declared) | set(out) and (port := _backend_port(repo_dir, ui_package)):
                out[name] = f"http://localhost:{port}"
    return out
