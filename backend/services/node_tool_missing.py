"""Fix #400: calistirma betiginin araci deponun hicbir bagimliliginda yoksa o paket uygulama adayi sayilmaz.

Kanit (BenLorantfy/nestjs-zod, d90aca7.log:127-128): `packages/nestjs-zod` `dev` = `vite`, `vite: command not found`,
cikis 127. `vite` ne paketin ne kokun bagimliligi, kilit dosyasinda da gecmiyor; paket bir kutuphane. Deponun calisan
uygulamasi `packages/example` (`nest start`). Karar yalniz KESIN sinyalde verilir: arac tek paketten gelen bilinen bir
arac, paket ve kok bagimliliklarinda yok, bir kilit dosyasi var ve aracin paketi kilitte de yok (dolayli kurulum da yok).
"""
import re
from pathlib import Path
from typing import Optional

from backend.services.stack_info import read_text_any

# arac -> onu kuran npm paketi
_TOOL_PACKAGE = {"vite": "vite", "next": "next", "nuxt": "nuxt", "nuxi": "nuxi", "astro": "astro", "nest": "@nestjs/cli",
                 "ng": "@angular/cli", "react-scripts": "react-scripts", "webpack": "webpack", "parcel": "parcel"}
_LOCKS = ("pnpm-lock.yaml", "package-lock.json", "yarn.lock", "bun.lock")


def missing_script_tool(pkg: Path, root: Path, script: Optional[str], script_tool) -> Optional[str]:
    """Betigin araci depoda hic kurulmayacaksa arac adi; emin olunamiyorsa None. `script_tool`: betik -> ilk arac adi."""
    from backend.services.detector_node import _run_scripts
    tool = script_tool(script) if isinstance(script, str) and script.strip() else None
    package = _TOOL_PACKAGE.get(tool or "")
    if not package:
        return None
    for manifest in (pkg, root / "package.json"):
        _, deps = _run_scripts(manifest)
        if any(package == k or (isinstance(v, str) and v.startswith(f"npm:{package}@")) for k, v in deps.items()):
            return None
    locks = [d / name for d in dict.fromkeys((pkg.parent, root)) for name in _LOCKS if (d / name).is_file()]
    if not locks:
        return None
    in_lock = re.compile(rf"(?:^|[\s'\"/]){re.escape(package)}(?=@|['\"]?\s*:|/\d)", re.MULTILINE)
    try:
        return None if any(in_lock.search(read_text_any(f)) for f in locks) else tool
    except OSError:
        return None
