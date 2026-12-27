"""Fix #783: Node tasimayan imajda (rust, golang, python, JDK) Node kurulumu ve arayuz derlemesi tek yerden uretilir.

Kanit (AsterCommunity/AsterYggdrasil 658a627.log:2077): `EOVERRIDE Override for react@^19.3.1 conflicts with direct dependency`.
Neden npm'in eskiligi degil: package.json `react`i hem dogrudan bagimlilik (^19.3.1) hem override (^19.2.7) yaziyor ve npm'in guncel
surumu de bunu reddeder (@npmcli/arborist node.js, assertRootOverrides). Depo bun kullaniyor (bun.lock); rust_embed bun kilidini
tanimadigi icin npm calistirmisti. Yani deponun paket yoneticisi korunmali.
Ikinci neden Node surumu: Debian'in apt paketi Node 20 / npm 9.2 (pretalx 658a627), Vite 8 ve Angular 22 yenisini ister. Dort ayri
modulde dort ayri apt satiri vardi. Kural: `n` ile deponun bildirdigi ana surum, bildirim yoksa guncel LTS; `n` dusse apt'nin Node'u.
Parcalarda cift tirnak ve dolar isareti yoktur (`sh -c "..."` icine konur); hata uyari yazar, asil komut surer.
"""
import json
import re
from pathlib import Path

from backend.services import node_engine_range, node_pm
from backend.services.stack_info import iter_repo_files, read_text_any

DEFAULT_MAJOR = 24  # guncel LTS
_N_URL = "https://raw.githubusercontent.com/tj/n/v10.2.0/bin/n"
_APT = "apt-get update && apt-get install -y --no-install-recommends curl ca-certificates"
_LOWEST_MAJOR, _HIGHEST_MAJOR = 14, 30
_MAX_PACKAGES = 40


def install(major: int) -> str:
    """curl'u olan Debian/Ubuntu imajinda Node; dusebilir, cagiran sarar."""
    return f"curl -fsSL -o /usr/local/bin/n {_N_URL} && chmod +x /usr/local/bin/n && n {major} && hash -r"


def install_any(major: int) -> str:
    """Alpine (musl) imajinda nodejs.org ikilisi calismaz; orada dagitimin paketi kurulur."""
    return f"if command -v apk; then apk add --no-cache nodejs npm; else {install(major)}; fi"


def prelude(major: int = DEFAULT_MAJOR) -> str:
    """Kapsayici on adimi: gerekirse curl, sonra Node; indirilemezse apt'nin Node'u. Hicbir durumda komutu durdurmaz."""
    return (f"(((command -v curl > /dev/null || ({_APT})) && {install(major)}) || ({_APT} nodejs npm)"
            " || echo 'UYARI: nodejs/npm kurulamadi, derlemeye devam ediliyor')")


def _package(folder: Path) -> dict:
    try:
        data = json.loads(read_text_any(folder / "package.json"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _declared(folder: Path) -> int | None:
    if (major := node_pm.declared_node_major(folder)) is not None:
        return major
    engines = _package(folder).get("engines")
    spec = engines.get("node") if isinstance(engines, dict) else None
    if not isinstance(spec, str):
        return None
    older = [m for m in range(DEFAULT_MAJOR, _LOWEST_MAJOR - 1, -1) if m % 2 == 0]
    newer = [m for m in range(DEFAULT_MAJOR + 1, _HIGHEST_MAJOR + 1)]
    return next((m for m in [*older, *newer] if node_engine_range.allows(spec, m)), None)


def major_for(folder: Path) -> int:
    """Klasorun bildirdigi Node ana surumu (.nvmrc, engines, volta; aralikta en yuksek LTS), yoksa guncel LTS."""
    return _declared(folder) or DEFAULT_MAJOR


def major_in(repo_dir: Path) -> int:
    """Hangi klasorde calisacagi bilinmeyen Node adimi icin: kok, yoksa bildirim yapan ilk alt paket."""
    packages = [p.parent for p in iter_repo_files(repo_dir, (".json",)) if p.name == "package.json"]
    folders = sorted(packages, key=lambda p: (len(p.parts), p.as_posix()))[:_MAX_PACKAGES]
    return next((major for folder in [repo_dir, *folders] if (major := _declared(folder)) is not None), DEFAULT_MAJOR)


def build_steps(folder: Path, major: int) -> str:
    """Deponun paket yoneticisiyle kurulum + `build`; komut `folder` icinde calisir."""
    manager = node_pm.detect_package_manager(folder)
    pinned = str(_package(folder).get("packageManager") or "")
    if manager == "pnpm":
        pin = node_pm.pnpm_engine_pin(folder) if major >= 16 else ""
        prepare = node_pm._pnpm_prep(major) + (node_pm.corepack_fetch("pnpm", pin or "") if major >= 16 else "")
        # Onaysiz derleme betikleri kurulumu dusurmesin (#161); `pnpm run` da ayni denetimi yaptigi icin ortamdan verilir
        return ("export COREPACK_ENABLE_DOWNLOAD_PROMPT=0 npm_config_strict_dep_builds=false pnpm_config_strict_dep_builds=false && "
                f"{prepare}pnpm install && pnpm run build")
    if manager == "yarn" and re.match(r"yarn@(?:[2-9]|\d{2,})\.", pinned) and major >= 16:  # npm'deki `yarn` paketi hep v1'dir
        return f"export COREPACK_ENABLE_DOWNLOAD_PROMPT=0 && {node_pm._pnpm_prep(major)}{node_pm.corepack_fetch('yarn')}yarn install && yarn run build"
    if manager in ("yarn", "bun"):
        exact = re.fullmatch(r"bun@\d+\.\d+\.\d+", pinned)
        return f"npm install -g {exact.group(0) if exact else manager} && {manager} install && {manager} run build"
    return f"{'npm ci' if (folder / 'package-lock.json').is_file() else 'npm install'} && npm run build"
