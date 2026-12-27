"""Fix #927: bellege sigmayan tsup derlemesinde tip dosyalari (.d.ts) uretilmez; gelistirme sunucusu onlari okumaz.

Kanit (Crossmint/crossmint-sdk, 2026-12-27): on workspace paketinin dokuzuncusu `NODE_OPTIONS=--max-old-space-size=8192 tsup`,
onuncusu 16384 istiyor; makinede 15,7 GB var, surec 6 GB'i gecince kesildi. Yuk `dts: true` asamasinda (TypeScript butun
programi kurar); JavaScript ciktisi ayni kalir. tsup'ta komut satiri ayar dosyasini gecersiz kilar.
Yalniz: (1) zincir bir `dev` betigiyle bitiyor, (2) derlenecek paketlerden biri toplam bellegin yarisindan cok yigin istiyor,
(3) derlenecek BUTUN paketlerin betigi yalin `tsup` ile bitiyor (tip dosyasini okuyan bir tsc/rollup adimi kalmasin). Aksi
halde komutlar ayni kalir.
"""
import re

from backend.services.node_heap_retry import memory_mb

FLAG = "--no-dts"
_HEAP = re.compile(r"--max-old-space-size[= ](\d+)")
_BARE_TSUP = re.compile(r"(?:^|\s)tsup$")
_DEV = re.compile(r"^dev(?:$|[:_-])")


def flagged(pm: str, final_script: str, commands: list[str], scripts: list[str]) -> list[str]:
    """Derleme komutlari; kosullar tutuyorsa sonlarina `--no-dts` eklenir. `scripts[i]`, `commands[i]`nin package.json betigidir."""
    if pm not in ("npm", "pnpm", "yarn") or not _DEV.match(final_script) or len(commands) != len(scripts):
        return commands
    asked = max((int(m) for s in scripts for m in _HEAP.findall(s)), default=0)
    if not asked or not all(_BARE_TSUP.search(s.strip()) for s in scripts):
        return commands
    memory = memory_mb()
    if memory is None or asked * 2 <= memory[0]:
        return commands
    return [f"{c} {'-- ' if pm == 'npm' else ''}{FLAG}" for c in commands]
