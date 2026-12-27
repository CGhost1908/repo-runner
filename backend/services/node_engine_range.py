"""Fix #662: yarn v1'in reddettigi bagimlilik araligi kapsayicinin Node surumunu de belirler.

Kanit (exa-studio/ApiVault 9ba21b4.log): yerel kurulumda `error nypm@0.2.0: The engine "node" is incompatible with this module.
Expected version "^14.16.0 || ... || ^19.0.0". Got "24.19.0"` (:1323) gorulup `--ignore-engines` ile gecildi (:1326); sonra on yuz
Windows imzasiyla kapsayiciya alindi (:2090), orada yine yerel ana surum (node:24) ve duz `yarn install` kullanildigi icin ayni hatayla
dustu (:2097). Yerel kural (env_manager) yalniz ana makinedeki kurulumu goruyordu.
Kural: gunlukte, bu servisin yarn.lock'unda bulunan paketlerin reddettigi araliklar okunur; hepsine uyan en yuksek LTS (cift) ana surum
secilir. Uyan yoksa surum degismez. Denetim once acik kalir; yarn baska bir paket yuzunden yine reddederse yerel yoldaki
`--ignore-engines` denemesi kapsayicida da bir kez yapilir.
"""
import json
import re
from pathlib import Path
from typing import Iterable, Optional

LOWEST_LTS = 14
_LATEST = 10_000  # `node:18` imaji o ana surumun son ara surumudur
_REJECTED = re.compile(r'error (\S+)@([\w.+-]+): The engine "node" is incompatible with this module\. Expected version "([^"]{1,200})"')
_COMPARATOR = re.compile(r"(\^|~|>=|<=|>|<|=)?\s*v?(\d{1,3}|[xX*])(?:\.(\d{1,5}|[xX*]))?(?:\.(\d{1,5}|[xX*]))?")


def _comparator_allows(op: str, parts: tuple, major: int) -> bool:
    if not parts[0].isdigit():
        return True
    want = tuple(int(p) if p and p.isdigit() else 0 for p in parts)
    have = (major, _LATEST, _LATEST)
    if op == "^" or (op in ("", "=") and not (parts[1] or "").isdigit()):
        return major == want[0]
    if op == "~":
        return major == want[0] and not (parts[1] or "").isdigit()
    if op == "<=" and not (parts[1] or "").isdigit():
        return major <= want[0]
    return {">=": have >= want, ">": have > want if parts[1] else major > want[0], "<": have < want, "<=": have <= want}.get(op, False)


def allows(spec: str, major: int) -> bool:
    """npm araligi `node:<major>` imajini (ana surumun sonuncusu) kabul ediyor mu; okunamayan aralik kabul sayilmaz."""
    for part in spec.split("||"):
        found = list(_COMPARATOR.finditer(part))
        if not found or _COMPARATOR.sub("", part).strip():
            continue
        if all(_comparator_allows(m.group(1) or "", m.groups()[1:], major) for m in found):
            return True
    return False


_UPPER = re.compile(r"(?:^|[\s,|(])<=?\s*v?\d")


_LOWER = re.compile(r"(?:^|[\s,|(])>=?\s*v?\d")


def has_upper_bound(spec) -> bool:
    """Fix #860: aralik hem alt (`>=22`) hem acik ust sinir (`<23`, `<=22.x`) yaziyor mu (bir pencere); `^`, `~`, tam surum,
    yalniz `>=` ve yalniz `<` (#790: `<20` yerel Node'u degistirmez) pencere sayilmaz."""
    return isinstance(spec, str) and bool(_UPPER.search(spec)) and bool(_LOWER.search(spec))


def engines_spec(pkg_dir: Path) -> Optional[str]:
    """Fix #860: `engines.node` metni; once paketin kendisi, yoksa en cok iki ust klasor (kok `package.json`)."""
    for folder in (pkg_dir, *pkg_dir.parents[:2]):
        try:
            data = json.loads((folder / "package.json").read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            continue
        engines = data.get("engines") if isinstance(data, dict) else None
        spec = engines.get("node") if isinstance(engines, dict) else None
        if isinstance(spec, str) and spec.strip():
            return spec
    return None


def upper_bound_major(pkg_dir: Path, current: int) -> Optional[int]:
    """Fix #860 (shipkeep `wanted node >=22 <23, current v24`): engines ust sinir yaziyor ve `current` ana surumu
    reddediliyorsa, araligi karsilayan `current`ten kucuk EN YUKSEK ana surum; aksi halde None (davranis degismez)."""
    spec = engines_spec(pkg_dir)
    if not has_upper_bound(spec) or allows(spec, current):
        return None
    return next((m for m in range(current - 1, LOWEST_LTS - 1, -1) if allows(spec, m)), None)


def _lock(pkg_dir: Path) -> str:
    try:
        text = (pkg_dir / "yarn.lock").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    return text if "yarn lockfile v1" in text[:300] else ""


def container_major(lines: Iterable, pkg_dir: Path, major: int) -> int:
    """Reddedilen araliklara uyan en yuksek LTS; ret yoksa, paket bu klasorun kilidinde degilse ya da uyan yoksa `major`."""
    chosen = _container_major_from_lock(lines, pkg_dir, major)
    return upper_bound_major(pkg_dir, chosen) or chosen  # Fix #860: engines ust siniri


def _container_major_from_lock(lines: Iterable, pkg_dir: Path, major: int) -> int:
    lock = _lock(pkg_dir)
    specs = set()
    for m in _REJECTED.finditer("\n".join(map(str, lines or []))):
        entry = rf'^"?{re.escape(m.group(1))}@[^\n]*:\n  version "{re.escape(m.group(2))}"'
        if re.search(entry, lock.replace("\r\n", "\n"), re.MULTILINE):
            specs.add(m.group(3))
    if not specs or all(allows(s, major) for s in specs):
        return major
    fits = [n for n in range(major, LOWEST_LTS - 1, -1) if n % 2 == 0 and all(allows(s, n) for s in specs)]
    return fits[0] if fits else major


def container_install(install: str, pkg_dir: Path) -> str:
    """yarn v1 kurulumu: yalniz engines reddinde ayni komut bir kez `--ignore-engines` ile yinelenir (cikti akar)."""
    if not re.fullmatch(r"yarn(?: install)?(?: --[\w-]+)*", install) or "--ignore-engines" in install or not _lock(pkg_dir):
        return install
    ok, log = "/tmp/rr_yarn.ok", "/tmp/rr_yarn.log"
    again = f"{install if 'install' in install else install.replace('yarn', 'yarn install', 1)} --ignore-engines"
    return (f"(({install} 2>&1 && touch {ok}) | tee {log}; [ -f {ok} ] || (grep -q 'is incompatible with this module' {log} && "
            f"echo UYARI yarn engines araligini reddetti: --ignore-engines ile bir kez yeniden deneniyor && {again}))")
