"""Rails uygulamasinin JS/CSS on kosulu: sunucudan once kapsayicida Node + dogru paket yoneticisi ile kurulum ve derleme.

Fix #219 yalniz `jsbundling-rails` + npm'i ve Debian'in Node'unu (18/20) biliyordu. Fix #444 gercek nedenleri kapsar:
  * sh1nj1/collavre 551180a: `npm ERR! EBADENGINE Required: {"node":">=24"}` -> `WARNING: JS build failed` ->
    Propshaft::MissingAssetError 'collavre_history.js' -> HTTP 500. Node, reponun bildirdigi ana surumde (yoksa 24) kurulur.
  * DFE-Digital/early-years-foundation-recovery: `packageManager: yarn@4`, ayrica `build:css` (cssbundling) betigi.
  * manyfold3d/manyfold (vite_rails; Vite gelistirmede ilk istekte derler) ve ElixirTeSS/TeSS (assets.rb node_modules
    yollari ekliyor): derleme betigi yok ama paketler kurulmadan sayfa cizilmez -> yalniz kurulum.
Hata uyari yazar, sunucu yine baslar. Parcada cift tirnak ve dolar isareti yoktur (`sh -c "..."` icine konur).
"""
import json
import re
from pathlib import Path
from typing import Optional

from backend.services.node_codegen import _dir_has_files, _gitignored, _read, _scripts
from backend.services.node_pm import declared_node_major

DEFAULT_NODE_MAJOR = 24
BUILDS_DIR = "app/assets/builds"
# Resmi ruby imajinda curl ve ca-certificates hazirdir; Debian'in nodejs/npm paketi gerekmez (tj/n README'sindeki yol).
_N_URL = "https://raw.githubusercontent.com/tj/n/master/bin/n"
_NODE_MODULES_ASSET = re.compile(r"assets\.paths\b[^\n]*node_modules|node_modules[^\n]*assets\.paths")


def node_install(major: int) -> str:
    return f"curl -fsSL -o /usr/local/bin/n {_N_URL} && chmod +x /usr/local/bin/n && n {major} && hash -r"


def _package(repo_dir: Path) -> Optional[dict]:
    try:
        data = json.loads(_read(repo_dir / "package.json"))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _manager(repo_dir: Path, package: dict) -> str:
    declared = str(package.get("packageManager") or "").split("@")[0]
    if declared in ("npm", "yarn", "pnpm"):
        return declared
    if (repo_dir / "yarn.lock").is_file():
        return "yarn"
    return "pnpm" if (repo_dir / "pnpm-lock.yaml").is_file() else "npm"


def _needs_modules_only(repo_dir: Path, has_gem) -> bool:
    if has_gem("vite_rails", "vite_ruby") and any((repo_dir / "config" / n).is_file() for n in ("vite.json",)):
        return True
    init = repo_dir / "config" / "initializers" / "assets.rb"
    return init.is_file() and bool(_NODE_MODULES_ASSET.search(
        "\n".join(ln for ln in _read(init).splitlines() if not ln.lstrip().startswith("#"))))


def tailwind_command(repo_dir: Path, has_gem) -> Optional[str]:
    """Fix #773: `tailwindcss-rails` CSS'i kendi derleyicisiyle uretir, Node gerekmez; `bin/dev` disinda kimse calistirmaz.

    vol1ura/Sat_9am_5km (4dde2e7): `The asset "tailwind.css" is not present in the asset pipeline.` -> her istek 500."""
    if not has_gem("tailwindcss-rails") or (repo_dir / BUILDS_DIR / "tailwind.css").is_file():
        return None
    if not _gitignored(BUILDS_DIR, _read(repo_dir / ".gitignore")):
        return None
    return "(bundle exec rails tailwindcss:build || echo WARNING: tailwind build failed)"


def js_build_command(repo_dir: Path, has_gem) -> Optional[str]:
    """Sunucudan once kosacak kabuk parcasi ya da None. `has_gem(*adlar)`: Gemfile ya da kilitte bildirilmis mi."""
    package = _package(repo_dir) if (repo_dir / "package.json").is_file() else None
    if package is None:
        return None
    scripts = _scripts(repo_dir)
    unbuilt = _gitignored(BUILDS_DIR, _read(repo_dir / ".gitignore")) and not _dir_has_files(repo_dir / BUILDS_DIR)
    names = [n for n, gem in (("build", "jsbundling-rails"), ("build:css", "cssbundling-rails"))
             if unbuilt and has_gem(gem) and isinstance(scripts.get(n), str) and scripts[n].strip()]
    if not names and not _needs_modules_only(repo_dir, has_gem):
        return None
    pm = _manager(repo_dir, package)
    if pm == "npm":
        install = "npm ci" if (repo_dir / "package-lock.json").is_file() else "npm install"
    else:
        # corepack Node 24 ile gelir ve packageManager surumunu (yoksa yarn 1 / guncel pnpm) indirir
        install = f"export COREPACK_ENABLE_DOWNLOAD_PROMPT=0 && corepack enable && {pm} install"
    steps = [node_install(declared_node_major(repo_dir) or DEFAULT_NODE_MAJOR),
             "export PUPPETEER_SKIP_DOWNLOAD=1", install, *(f"{pm} run {n}" for n in names)]
    return "(" + " && ".join(steps) + " || echo WARNING: JS build failed)"
