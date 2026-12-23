"""Fix #253: oyun alani/ornek, calistirilan paketin KENDI adini iceri aktariyorsa, o paketin hazirlik betigi dev'den once calisir.

Imzalar: Nuxt modulu `playground/nuxt.config.ts` icinde `modules: ['<kok paket adi>']` -> `NUXT_B8017 The module ... could
not be loaded`; kutuphane ornegi `import ... from '<kok paket adi>'` -> `Failed to resolve entry for package`. Paketin
`main/exports` hedefi (`dist/`) surume girmez; onu uretmeden dev sunucusu kendi paketini cozemez.

Kural yalniz kesin sinyalde calisir; belirsizlikte komut ayni kalir:
  * calistirilan package.json'un `name` degeri, paket icindeki bir oyun alani/ornek dizininde (playground, example,
    examples/*, demo) tirnakli olarak (`'ad'`, `"ad"`, `'ad/...`) gecen bir kaynak/yapilandirma dosyasinda var;
  * kokte betiklerden biri var; oncelik: `dev:prepare` > `prepack` > `build` (ilk bulunan tek betik calisir);
  * `dist/` dizini zaten dolu degil; komut ve yasam dongusu betikleri (preinstall/postinstall/prepare/predev/dev/
    prestart/start) o betigi zaten cagirmiyor (#214 ve #244 komutlarinin ya da betiginin yaptigi isi ikilemez).
Komut `(<pm> run <betik> || echo WARNING...) && <komut>`: hazirlik basarisiz olsa da baslatma denenir (eskisinden kotu degil).
Yalniz komut dizesi uretilir; dosya sistemine yazilmaz, sistem programi kurulmaz.
"""
import json
import re
from pathlib import Path
from typing import Optional

PREPARE_SCRIPTS = ("dev:prepare", "prepack", "build")   # oncelik sirasi
_EXAMPLE_DIRS = ("playground", "example", "demo")
_EXAMPLE_PARENTS = ("examples",)
_SOURCE_EXT = {".ts", ".mts", ".cts", ".js", ".mjs", ".cjs", ".vue", ".svelte", ".tsx", ".jsx", ".json5"}
_SKIP_DIRS = {"node_modules", ".nuxt", ".output", ".svelte-kit", "dist", ".git", ".next"}
_LIFECYCLE = ("preinstall", "install", "postinstall", "prepare", "predev", "dev", "prestart", "start")
_MAX_FILES = 400
_PM_OK = ("npm", "yarn", "pnpm")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _pkg(pkg_dir: Path) -> dict:
    try:
        data = json.loads(_read(pkg_dir / "package.json"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _example_dirs(pkg_dir: Path) -> list[Path]:
    out = [pkg_dir / d for d in _EXAMPLE_DIRS if (pkg_dir / d).is_dir()]
    for parent in _EXAMPLE_PARENTS:
        base = pkg_dir / parent
        if base.is_dir():
            out += sorted(p for p in base.iterdir() if p.is_dir() and p.name not in _SKIP_DIRS)
    return out


def imports_own_name(pkg_dir: Path, name: str) -> bool:
    """Oyun alani/ornek dizinlerinden birinde paketin kendi adi tirnakli gecen dosya var mi (en cok _MAX_FILES dosya)."""
    pattern = re.compile(r"""['"]""" + re.escape(name) + r"""(?:['"]|/)""")
    seen = 0
    for ex in _example_dirs(pkg_dir):
        stack = [ex]
        while stack:
            cur = stack.pop()
            try:
                entries = sorted(cur.iterdir())
            except OSError:
                continue
            for e in entries:
                if e.is_dir():
                    if e.name not in _SKIP_DIRS:
                        stack.append(e)
                elif e.suffix in _SOURCE_EXT:
                    seen += 1
                    if seen > _MAX_FILES:
                        return False
                    if e.stat().st_size < 400_000 and pattern.search(_read(e)):
                        return True
    return False


def prepare_script(pkg_dir: Path) -> Optional[str]:
    """Kural tetiklenirse calisacak betik adi (dev:prepare > prepack > build); yoksa None."""
    data = _pkg(pkg_dir)
    name, scripts = data.get("name"), data.get("scripts")
    if not isinstance(name, str) or not name or not isinstance(scripts, dict):
        return None
    chosen = next((s for s in PREPARE_SCRIPTS if isinstance(scripts.get(s), str) and scripts[s].strip()), None)
    if chosen is None or not imports_own_name(pkg_dir, name):
        return None
    return chosen


def with_self_import_prepare(pkg_path: Path, pm: str, run_cmd: Optional[str]) -> Optional[str]:
    """Fix #253: hazirlik betigini komutun basina ekler; belirsizse komut ayni kalir."""
    from backend.services.detector_node import _ENV_PREFIX_RE, _PM_RUN_RE
    if not run_cmd or pm not in _PM_OK:
        return run_cmd
    pkg_dir = pkg_path.parent
    script = prepare_script(pkg_dir)
    if script is None or script in run_cmd.replace("&&", " ").split():
        return run_cmd
    try:
        if (pkg_dir / "dist").is_dir() and any((pkg_dir / "dist").iterdir()):
            return run_cmd
    except OSError:
        return run_cmd
    scripts = _pkg(pkg_dir)["scripts"]
    own = re.compile(rf"(?<![\w:-]){re.escape(script)}(?![\w:-])")
    env = _ENV_PREFIX_RE.match(run_cmd)
    rest = run_cmd[env.end():] if env else run_cmd
    m = _PM_RUN_RE.match(rest)
    hooks = [*_LIFECYCLE, *([f"pre{m.group(1)}", m.group(1)] if m else [])]
    for k in hooks:
        body = scripts.get(k)
        if isinstance(body, str) and own.search(body):
            return run_cmd
    prep = f"({pm} run {script} || echo WARNING: {script} failed)"
    return f"{prep} && {env.group(0) if env else ''}{rest}"
