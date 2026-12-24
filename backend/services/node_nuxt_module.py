"""Fix #401: Nuxt modulu derlenmis `dist/runtime/*.js` disa aciyorsa stub yetmez, `dev:prepare`den sonra tam derleme calisir.

Kanit (nuxt-content/nuxt-llms 46c019b.log:102, nuxt-modules/mcp-toolkit 3a6d12d.log:398):
`[nitro]  ERROR  Error: Could not load ...\\dist\\runtime\\index.js: ENOENT`; ardindan `Building server` hic bitmez.
`nuxt-module-build build --stub` `dist/runtime`i `src/runtime`a baglar: orada `index.ts` var, `index.js` yok. Paketin
`exports` alani ise `./dist/runtime/index.js` der ve oyun alani paketin kendi adindan (`<ad>/runtime`) onu yukler.

mcp-toolkit'te kok `dev` = `turbo run dev --filter=<oyun alani>`; turbo.json `dev -> dev:prepare -> ^dev:prepare` stub'i
yeniden uretip tam derlemeyi ezer. Bu durumda hedef paketin `dev` betigi dogrudan calistirilir.
"""
import json
import re
from pathlib import Path
from typing import Optional

from backend.services.stack_info import read_text_any

_REAL_BUILD = re.compile(r"\bnuxt-module-build\s+build\b(?!\s+--stub)")
_STUB_BUILD = re.compile(r"\bnuxt-module-build\s+build\s+--stub\b")
_RUNTIME_EXPORT = re.compile(r"^(?:\./)?dist/runtime/([A-Za-z0-9_./-]+)\.m?js$")
_TURBO_DEV = re.compile(r"^turbo\s+(?:run\s+)?dev\s+--filter[=\s]['\"]?((?:@[\w.-]+/)?[\w.-]+)['\"]?$")


def _manifest(pkg_dir: Path) -> dict:
    try:
        data = json.loads(read_text_any(pkg_dir / "package.json"))
    except (OSError, ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def full_build_script(pkg_dir: Path) -> Optional[str]:
    """Stub'tan sonra calisacak tam derleme betigi (prepack > build); stub zaten yetiyorsa None."""
    from backend.services.detector_node import _ws_entry_paths
    data = _manifest(pkg_dir)
    scripts = data.get("scripts")
    if not isinstance(scripts, dict) or not _STUB_BUILD.search(str(scripts.get("dev:prepare") or "")):
        return None
    runtime = pkg_dir / "src" / "runtime"
    names = [m.group(1) for p in _ws_entry_paths(data, include_main=False) if (m := _RUNTIME_EXPORT.match(p))]
    if not any(".." not in n.split("/") and (runtime / f"{n}.ts").is_file()
               and not any((runtime / f"{n}{e}").exists() for e in (".js", ".mjs")) for n in names):
        return None
    return next((s for s in ("prepack", "build")
                 if isinstance(scripts.get(s), str) and _REAL_BUILD.search(scripts[s])), None)


def is_turbo_dev_of(script: object, target_name: str) -> bool:
    """Kok betik yalniz `turbo run dev --filter=<target_name>` mi (baska gorev, bayrak ya da zincir yok)."""
    m = _TURBO_DEV.match(script.strip()) if isinstance(script, str) else None
    return bool(m and m.group(1) == target_name)
