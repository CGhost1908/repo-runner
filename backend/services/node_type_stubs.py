"""Fix #580: tur dosyasi icermeyen `@types/*` yer tutuculari TypeScript derlemesini dusurmesin.

Kanit (Crossmint/crossmint-sdk 4c206d0): `error TS2688: Cannot find type definition file for 'color-convert'. ... implicit type
library`. Kilitsiz kurulumda (#406) @types/color@4.2.0'in `@types/color-convert: *` bagimliligi 3.0.1'e cozuldu; o surum
"Stub TypeScript definitions entry ... provides its own types" diyen bos pakettir (kilitte 2.0.4). TypeScript `node_modules/@types`
altindaki HER klasoru ortuk kitaplik sayar ve bos olanda durur. Paket hicbir tur tasimadigindan kurulumdan sonra kaldirilir.
Yalniz kurulumun kendi olusturdugu `node_modules/@types` girdisi silinir; baglanti ise yalniz baglanti (hedef durur).
"""
import json
import os
import shutil
from pathlib import Path

MAX_DEPTH = 3


def _types_dirs(root: Path) -> list[Path]:
    out, level = [], [root]
    for _ in range(MAX_DEPTH + 1):
        nxt = []
        for folder in level:
            types = folder / "node_modules" / "@types"
            if types.is_dir() and not _is_link(types):
                out.append(types)
            try:
                nxt += [d for d in folder.iterdir() if d.is_dir() and not _is_link(d)
                        and d.name != "node_modules" and not d.name.startswith(".")]
            except OSError:
                continue
        level = nxt
    return out


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _is_stub(package: Path) -> bool:
    try:
        meta = json.loads((package / "package.json").read_text(encoding="utf-8"))
        return (isinstance(meta, dict) and str(meta.get("description", "")).startswith("Stub TypeScript definitions")
                and not meta.get("types") and not meta.get("typings") and not any(package.glob("*.d.*ts")))
    except (OSError, ValueError):
        return False


def prune(root: Path) -> list[str]:
    """Kaldirilan yer tutucularin adlari (`@types/x`)."""
    removed = []
    for types in _types_dirs(root):
        for package in [p for p in types.iterdir() if _is_stub(p)]:
            try:
                if package.is_symlink():
                    package.unlink()
                elif package.is_junction():
                    os.rmdir(package)
                else:
                    shutil.rmtree(package)
            except OSError:
                continue
            removed.append(f"@types/{package.name}")
    return sorted(set(removed))
