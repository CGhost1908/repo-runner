"""Fix #403: yalniz `tsc` calistiran workspace bagimliligi tur hatasi verse de ciktisini yazar; zincir durmaz.

Kanit (Hikarinagi/web d64b8fa.log): `packages/apm-node` `tsc -p tsconfig.json` `src/api.ts(38,79): error TS2322` verip
2 ile cikti; ama ayni kosunun klasorunde `packages/apm-node/dist` icinde api.js, index.js, register.js... hepsi vardi.
tsc'de cikis 2 "tani var, cikti URETILDI" demektir; ciktiyi yalniz `noEmitOnError`/`noEmit` engeller. On derleme `&&`
ile baglandigi icin uygulama hic baslatilmadi. Artik adim `(derleme || echo WARNING...)` olur: gercekten cikti yoksa
uygulama eksik modulle duser, eskisinden kotu olmaz.

Kok `dev` = `pnpm <derle> && pnpm --filter T dev` ve <derle> = `pnpm --filter T^... build` ise ayni derlemeyi yineleyip
yine dururdu; bagimliliklar zaten derlendiginden hedefin `dev` betigi dogrudan calistirilir.
"""
import re
from pathlib import Path
from typing import Optional

from backend.services.stack_info import read_text_any

_TSC_ONLY = re.compile(r"^tsc(?:\s+(?:-p|--project)\s+([\w./-]+))?$")
_BLOCKS_EMIT = re.compile(r"\"(?:noEmitOnError|noEmit|emitDeclarationOnly)\"\s*:\s*true")
_EXTENDS = re.compile(r"\"extends\"\s*:\s*\"(\.{1,2}/[\w./-]+)\"")
_NAME = r"((?:@[\w.-]+/)?[\w.-]+)"
_PREP_THEN_DEV = re.compile(rf"^pnpm\s+(?:run\s+)?([\w:.-]+)\s*&&\s*pnpm\s+(?:--filter|-F)[\s=]+{_NAME}\s+(?:run\s+)?dev$")


def emits_despite_type_errors(pkg_dir: Path, build: object) -> bool:
    """Betik yalniz `tsc [-p X]` mi ve tsconfig zinciri hatada ciktiyi engellemiyor mu? Okunamayan yapilandirma: False."""
    m = _TSC_ONLY.match(build.strip()) if isinstance(build, str) else None
    if not m:
        return False
    cfg = pkg_dir / (m.group(1) or "tsconfig.json")
    if cfg.is_dir():
        cfg = cfg / "tsconfig.json"
    for _ in range(5):
        try:
            text = read_text_any(cfg)
        except OSError:
            return False
        if _BLOCKS_EMIT.search(text):
            return False
        ext = _EXTENDS.search(text)
        if not ext:
            return True
        cfg = cfg.parent / ext.group(1)
        if cfg.suffix != ".json":
            cfg = cfg.with_name(cfg.name + ".json")
    return False


def dev_target_after_dependency_build(scripts: dict, script: str) -> Optional[str]:
    """`<script>` yalniz 'T'nin bagimliliklarini derle, sonra T dev' ise T; degilse None."""
    m = _PREP_THEN_DEV.match(str(scripts.get(script) or "").strip())
    if not m:
        return None
    prep, target = m.groups()
    only_deps = rf"^pnpm\s+(?:--filter|-F)[\s=]+['\"]?{re.escape(target)}\^\.\.\.['\"]?\s+(?:(?:run|--if-present|-r)\s+)*build$"
    return target if re.match(only_deps, str(scripts.get(prep) or "").strip()) else None
