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

from backend.services.node_nuxt_module import full_build_script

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


# --- Fix #309: kok tsconfig `extends` henuz uretilmemis `.nuxt/tsconfig.json`a isaret ediyor (#253'un genislemesi) ------
# Imza (itpropro/nuxt-oidc-auth): `tsconfig.json` -> `"extends": ["./.nuxt/tsconfig.json", ...]`; `.nuxt/` surume girmez ve
# playground kendi adini degil `../src/module` yolunu yukler (#253 sinyali yok). Vite/esbuild her `.ts` donusumunde
# `[TSCONFIG_ERROR] Failed to load tsconfig '.nuxt/tsconfig.json': Tsconfig not found` ile 500 verir. Kokun
# `dev:prepare` betigi (nuxt-module-build + nuxi prepare) o dosyayi uretir; `prepare` yalniz icinde `nuxi prepare` /
# `nuxt-module-build prepare` / `nuxt prepare` geciyorsa aday olur (yasam dongusu betigi oldugundan kurulum zaten
# calistirdiysa asagidaki yasam dongusu denetimi komutu degistirmez).
_GENERATED_TSCONFIG = re.compile(r"(?:^|/)\.nuxt/tsconfig(?:\.[\w-]+)?\.json$")
_PREPARE_BODY = re.compile(r"(?<![\w-])(?:nuxi|nuxt)\s+prepare\b|nuxt-module-build\s+prepare\b")


# Fix #884 (nuxt-content/docus 6e808fa): `cd docs && nuxt dev --extends ../layer`; katmanin tsconfig'i `references` ile kendi
# `.nuxt/tsconfig.app.json`una bakiyor. `nuxt dev` yalniz docs/.nuxt'u uretir, katmaninki icin `dev:prepare` gerekir (sayfa 500).
_LAYER_DEV = re.compile(r"(?:\bcd\s+([\w./-]+)\s*&&[^&|;]*)?\bnux(?:t|i)\s+dev\b[^&|;]*?\s--extends[=\s]+(\.{1,2}/[\w./-]+|[\w-][\w./-]*)")


def _layer_misses_generated_tsconfig(pkg_dir: Path, scripts: dict) -> bool:
    for folder, layer in (found for body in scripts.values() if isinstance(body, str) for found in _LAYER_DEV.findall(body)):
        base = (pkg_dir / folder / layer).resolve()
        if not base.is_relative_to(pkg_dir.resolve()):
            continue
        refs = re.findall(r'"(\.?/?\.nuxt/tsconfig(?:\.[\w-]+)?\.json)"', _read(base / "tsconfig.json"))
        if any(not (base / ref).is_file() for ref in refs):
            return True
    return False


def _tsconfig_extends(pkg_dir: Path) -> list[str]:
    text = re.sub(r"(?m)^\s*//[^\n]*$", "", _read(pkg_dir / "tsconfig.json"))
    try:
        data = json.loads(text)
    except ValueError:
        return []
    ext = data.get("extends") if isinstance(data, dict) else None
    return [e for e in ([ext] if isinstance(ext, str) else ext if isinstance(ext, list) else []) if isinstance(e, str)]


def tsconfig_prepare_script(pkg_dir: Path) -> Optional[str]:
    """Kok tsconfig var olmayan `.nuxt/tsconfig*.json`a extend ediyorsa calisacak hazirlik betigi (dev:prepare > prepare); yoksa None."""
    missing = [e for e in _tsconfig_extends(pkg_dir)
               if _GENERATED_TSCONFIG.search(e.replace("\\", "/")) and not (pkg_dir / e).is_file()]
    scripts = _pkg(pkg_dir).get("scripts")
    if not isinstance(scripts, dict) or not (missing or _layer_misses_generated_tsconfig(pkg_dir, scripts)):
        return None
    if isinstance(scripts.get("dev:prepare"), str) and scripts["dev:prepare"].strip():
        return "dev:prepare"
    body = scripts.get("prepare")
    return "prepare" if isinstance(body, str) and _PREPARE_BODY.search(body) else None


def with_self_import_prepare(pkg_path: Path, pm: str, run_cmd: Optional[str]) -> Optional[str]:
    """Fix #253 (+#309): hazirlik betigini komutun basina ekler; belirsizse komut ayni kalir."""
    from backend.services.detector_node import _ENV_PREFIX_RE, _PM_RUN_RE
    if not run_cmd or pm not in _PM_OK:
        return run_cmd
    pkg_dir = pkg_path.parent
    script = prepare_script(pkg_dir)
    via_tsconfig = script is None
    if via_tsconfig:
        script = tsconfig_prepare_script(pkg_dir)
    if script is None or script in run_cmd.replace("&&", " ").split():
        return run_cmd
    try:
        if not via_tsconfig and (pkg_dir / "dist").is_dir() and any((pkg_dir / "dist").iterdir()):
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
    full = full_build_script(pkg_dir) if script == "dev:prepare" else None
    if full:  # Fix #401: exports derlenmis dist/runtime/*.js istiyor, stub yalniz .ts baglar
        prep += f" && ({pm} run {full} || echo WARNING: {full} failed)"
    return f"{prep} && {env.group(0) if env else ''}{rest}"


# --- Fix #261: ornek/oyun alani KARDES workspace paketini iceri aktariyor (#253'un genislemesi) -----------------------
# Imza: `Error: Failed to resolve entry for package "<kardes paket>"` (+ `No known conditions for "." specifier`): kardes
# paketin `exports/main` hedefi (`dist/`) derlenmemis. Ornek workspace uyesi; kok ya da ornek dev'i calistirir.
# Kural yalniz kesin sinyalde calisir: ornek, kardesi workspace bagimliligi olarak bildiriyor VE kaynaginda tirnakli
# iceri aktariyor; kardesin giris dosyalari diskte yok; betik: prepack > build > package (`package` yalniz svelte-package
# cagiriyorsa). `build` bir uygulama derlemesiyse (vite/vp/svelte-kit/next/nuxt build) ve `package` svelte-package
# cagiriyorsa kutuphaneyi `package` uretir, o secilir.
SIBLING_SCRIPTS = ("prepack", "build", "package")
_EXAMPLE_PATH_PARTS = {"example", "examples", "demo", "demos", "playground", "playgrounds"}
_APP_BUILD_RE = re.compile(r"^(?:vp|vite|svelte-kit|next|nuxt|nuxi|astro|remix)\s+build\b")
_SVELTE_PACKAGE_RE = re.compile(r"(?<![\w-])svelte-package(?![\w-])")
_INSTALL_HOOKS = ("preinstall", "install", "postinstall", "prepare")
_MAX_SIBLINGS = 3
_BUILD_OUT_DIRS = frozenset({"dist", "build", "out"})
_SAFE_LEAF = re.compile(r"^(?:\./)?[A-Za-z0-9_][A-Za-z0-9_./-]*$")


def _leaf_paths(data: dict) -> list[str]:
    out: list[str] = []

    def walk(node: object, depth: int = 0) -> None:
        if isinstance(node, str):
            out.append(node)
        elif isinstance(node, list) and depth < 6:
            for item in node:
                walk(item, depth + 1)
        elif isinstance(node, dict) and depth < 6:
            for v in node.values():
                walk(v, depth + 1)

    for key in ("main", "module", "svelte", "exports"):
        walk(data.get(key))
    return [p for p in out if "*" not in p]


def _entries_missing(pkg_dir: Path, data: dict) -> bool:
    """True: giris dosyalari bildirilmis, hicbiri kaynak degil ve en az biri diskte yok. Guvensiz yol/kaynak giris: False."""
    leaves = [p for p in _leaf_paths(data) if not p.lower().endswith(".d.ts")]  # yalniz calisma zamani girisleri
    if not leaves:
        return False
    root = pkg_dir.resolve()
    missing = False
    for rel in leaves:
        if not _SAFE_LEAF.match(rel) or ".." in rel.split("/"):
            return False
        rel = rel[2:] if rel.startswith("./") else rel
        # Fix #869: `dist/X.svelte` svelte-package CIKTISIDIR, kaynak degil; yalniz derleme cikti klasoru disindaki
        # kaynak girisi (`src/Comp.svelte`) derleme ihtiyacini ortadan kaldirir.
        if rel.lower().endswith((".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte")) and rel.split("/")[0] not in _BUILD_OUT_DIRS:
            return False
        if not (root / rel).exists():
            missing = True
    return missing


def sibling_prepare_script(scripts: dict) -> Optional[str]:
    """prepack > build > package. `package` yalniz svelte-package cagiriyorsa; app-derleme `build` varken `package` kazanir."""
    def body(k: str) -> str:
        v = scripts.get(k)
        return v.strip() if isinstance(v, str) else ""

    svelte_pkg = bool(_SVELTE_PACKAGE_RE.search(body("package")))
    if body("prepack"):
        return "prepack"
    if body("build") and not (svelte_pkg and _APP_BUILD_RE.match(body("build"))):
        return "build"
    return "package" if svelte_pkg else None


def _imports_sibling(member_dir: Path, name: str) -> bool:
    pattern = re.compile(r"""['"]""" + re.escape(name) + r"""(?:['"]|/)""")
    seen = 0
    stack = [member_dir]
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
                try:
                    if e.stat().st_size < 400_000 and pattern.search(_read(e)):
                        return True
                except OSError:
                    continue
    return False


def _hook_calls(scripts: dict, script: str) -> bool:
    own = re.compile(rf"(?<![\w:-]){re.escape(script)}(?![\w:-])")
    return any(isinstance(scripts.get(k), str) and own.search(scripts[k]) for k in _INSTALL_HOOKS)


def sibling_prepare_commands(pkg_path: Path, pm: str, run_cmd: str) -> list[tuple[str, str, str]]:
    """[(paket adi, betik, komut)]; belirsizlikte bos liste."""
    from backend.services.detector_node import (
        _WS_PKG_NAME, _workspace_package_jsons, _ws_build_cmd, _ws_json, _ws_root)
    pkg_dir = pkg_path.parent
    ws_root = _ws_root(pkg_dir)
    if ws_root is None:
        return []
    ws_root = ws_root.resolve()
    members = {}
    for p in _workspace_package_jsons(ws_root):
        data = _ws_json(p)
        if isinstance(data.get("name"), str) and data["name"]:
            members[data["name"]] = (p.parent.resolve(), data)

    def example_like(d: Path) -> bool:
        try:
            return any(x.lower() in _EXAMPLE_PATH_PARTS for x in d.relative_to(ws_root).parts)
        except ValueError:
            return False

    here = pkg_dir.resolve()
    importers = ([n for n, (d, _) in sorted(members.items()) if example_like(d)] if here == ws_root
                 else [n for n, (d, _) in members.items() if d == here and example_like(d)])
    root_scripts = _ws_json(ws_root / "package.json").get("scripts")
    root_scripts = root_scripts if isinstance(root_scripts, dict) else {}
    out: list[tuple[str, str, str]] = []
    for imp in importers:
        imp_dir, imp_data = members[imp]
        deps = {k: v for key in ("dependencies", "devDependencies") if isinstance(imp_data.get(key), dict)
                for k, v in imp_data[key].items()}
        for name in sorted(deps):
            if name == imp or name not in members or any(o[0] == name for o in out):
                continue
            sib_dir, sib = members[name]
            scripts = sib.get("scripts") if isinstance(sib.get("scripts"), dict) else {}
            script = sibling_prepare_script(scripts)
            if script is None or not _WS_PKG_NAME.match(name) or not _entries_missing(sib_dir, sib):
                continue
            if name in run_cmd or _hook_calls(scripts, script) or _hook_calls(root_scripts, script):
                continue
            if not _imports_sibling(imp_dir, name):
                continue
            out.append((name, script, _ws_build_cmd(pm, name, script)))
    return out[:_MAX_SIBLINGS]


def with_sibling_import_prepare(pkg_path: Path, pm: str, run_cmd: Optional[str]) -> Optional[str]:
    """Fix #261: ornegin ice aktardigi derlenmemis kardes workspace paketinin betigi (prepack > build > package) dev'den
    once bir kez calisir. Belirsizse komut ayni kalir."""
    if not run_cmd or pm not in _PM_OK:
        return run_cmd
    cmds = sibling_prepare_commands(pkg_path, pm, run_cmd)
    if not cmds:
        return run_cmd
    prep = " && ".join(f"({c} || echo WARNING: {s} failed for {n})" for n, s, c in cmds)
    return f"{prep} && {run_cmd}"
