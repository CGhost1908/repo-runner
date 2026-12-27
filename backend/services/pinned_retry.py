"""Fix #623: derlenemeyen paketin sabiti gevsetilir, dosyadaki oteki sabitler kalir.

Kanit (bitmakerla/estela 63cc551.log): `ERROR: Failed to build 'mysqlclient' when getting requirements to build wheel`
sonrasi esnek kurulum BUTUN sabitleri atti, `django==3.1.14` yerine yenisi geldi ve uygulama
`ImportError: cannot import name 'force_text' from 'django.utils.encoding'` ile dustu.

Yol: `uv pip install -r <dosya> --override <gevsetilenler>`. Yeni surum baska bir paketin istegiyle (awscli `PyYAML<5.4`)
catissa da kurulabilir; pip'te bunun karsiligi yoktur. Kurulum her dustugunde adi gecen paket bir basamak ilerler:
  1. sabitteki surum ya da ustu, yalniz hazir tekerlek  2. ayni aralik, kaynaktan derleme de olur  3. paket atlanir
     (kurulan baska bir paket onu zorunlu istiyorsa atlanmaz, #656)
Adi okunamayan hata, korunacak baska sabit olmamasi, uv yoklugu ya da biten basamaklar -> None: eski esnek kurulum calisir.
"""
import re
import shutil
from pathlib import Path
from typing import Callable, Optional

from backend.services import path_guard

MAX_ROUNDS = 14
MAX_INCLUDE_DEPTH = 3
WHEEL_ONLY, ANY_BUILD, SKIP = 1, 2, 3
OVERRIDE_NAME = "repo-runner-fix623-overrides.txt"
_PKG = r"([A-Za-z0-9][A-Za-z0-9._-]*)"
# Tek okunusu var: `=` hem islec hem surum sayilabilseydi uzun kosullu satirda arama ustel surerdi.
_SPECS = r"(?:[=<>~!]+[^\s,=<>~!]+(?:,\s*[=<>~!]+[^\s,=<>~!]+)*)"
_FAILED = tuple(re.compile(p, re.M) for p in (
    rf"Failed to build '{_PKG}(?:==[^']*)?' when",  # pip >= 25
    rf"Failed building wheel for {_PKG}\s*$",
    rf"^\s*╰─> {_PKG}\s*$",
    rf"No matching distribution found for {_PKG}",
    rf"Failed to (?:download and )?build `{_PKG}(?:==[^`]*| @ [^`]*)?`",  # uv
    rf"Wheels are required for `{_PKG}`",
    # Fix #657: `ad>=2.18.4,<=2.34.1 has no usable wheels` araligin ucunu ad saniyordu; kosul butun okunur, satir kirilabilir
    rf"(?<![\w.,<>=~!-]){_PKG}(?:\[[^\]]*\])?{_SPECS}?\s+ha(?:s|ve)\s+no\s+(?:usable\s+)?wheels",
    rf"there (?:is|are) no versions? of {_PKG}",
    rf"Because {_PKG} was not found in the package registry",
))
_NOT_A_NAME = re.compile(r"v?\d+(?:[.-]\d+)*(?:[.-]?(?:a|b|rc|post|dev)\d*)*", re.I)  # Fix #657: surum numarasi
_LINE = re.compile(rf"^{_PKG}\s*(\[[^\]]*\])?\s*([^;#]*)")
_MISSING = re.compile(rf"The package `{_PKG}` requires `{_PKG}[^`]*`, but it's not installed")  # `uv pip check`
_VERSION = re.compile(r"(?:==|~=|>=)\s*(\d[\w.]*?)(?:\.\*)?(?:\+[\w.]+)?\s*(?:,|$)")


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def failed_packages(output: str) -> list[str]:
    """pip/uv ciktisinda kurulamadigi adiyla yazan paketler (normallesmis); yerel yol, URL ya da surum sayilmaz."""
    names = (n.rstrip(".") for rx in _FAILED for n in rx.findall(output))
    return list(dict.fromkeys(norm(n) for n in names if not _NOT_A_NAME.fullmatch(n)))


def requirements(req_file: Path, repo_dir: Path, depth: int = 0) -> dict[str, tuple[str, str]]:
    """{ad: (ek, surum kosulu)}; `-r` ile alinan depo ici dosyalar dahil."""
    out: dict[str, tuple[str, str]] = {}
    if depth > MAX_INCLUDE_DEPTH or not path_guard.is_inside(repo_dir, req_file):
        return out
    try:
        lines = req_file.read_text(encoding="utf-8-sig", errors="ignore").splitlines()
    except OSError:
        return out
    for raw in lines:
        line = re.split(r"(?:^|\s)#", raw, maxsplit=1)[0].split(" --hash", 1)[0].strip().rstrip("\\").strip()
        if inc := re.match(r"(?:-r|--requirement)[\s=]+(\S+)", line):
            out = {**requirements(req_file.parent / inc.group(1), repo_dir, depth + 1), **out}
        elif (m := _LINE.match(line)) and not re.match(r"\s*(?:://|/)", line[m.end(1):]):
            out.setdefault(norm(m.group(1)), (m.group(2) or "", m.group(3).strip()))
    return out


def _is_pin(spec: str) -> bool:
    return bool(re.search(r"==|~=|<", spec)) and not spec.startswith("@")


def override_lines(levels: dict[str, int], reqs: dict[str, tuple[str, str]]) -> list[str]:
    out = []
    for name, level in levels.items():
        extras, spec = reqs.get(name, ("", ""))
        version = _VERSION.search(spec)
        out.append(f"{name}; python_version < '0'" if level >= SKIP
                   else f"{name}{extras}" + (f">={version.group(1)}" if version else ""))
    return out


def _command(python_bin: Path, req_name: str, extras: list[str], override: Path, levels: dict[str, int], text: str) -> list[str]:
    cmd = ["uv", "pip", "install", "--python", str(python_bin), "-r", req_name, *extras, "--override", str(override)]
    for name, level in levels.items():
        cmd += ["--only-binary", name] if level == WHEEL_ONLY else []
    # pip butun dizinlere birlikte bakar; uv ilk dizinde durur (PyTorch'un ek dizini yuzunden oteki paketler bulunmaz)
    return [*cmd, "--index-strategy", "unsafe-best-match"] if "--extra-index-url" in text else cmd


def _drop_broken(python_bin: Path, skipped: list[str], run: Callable[[list[str], Callable[[str], None]], int],
                 log: Callable[[str], None]) -> bool:
    """Fix #656: atlanan paketi zorunlu isteyen kurulu paket var mi (pydantic -> pydantic-core)? Varsa o da kaldirilir:
    kalirsa eski esnek kurulum onu "zaten kurulu" sayar ve ayni derlenemeyen surumu yine ister."""
    seen: list[str] = []
    run(["uv", "pip", "check", "--python", str(python_bin)], seen.append)
    broken = {norm(owner): norm(dep) for owner, dep in _MISSING.findall("\n".join(seen)) if norm(dep) in skipped}
    if not broken:
        return False
    log("[RETRY] Atlanan paket başka bir paketin zorunlu bağımlılığı, atlanamaz (Fix #656): "
        + ", ".join(f"{owner} -> {dep}" for owner, dep in broken.items()))
    run(["uv", "pip", "uninstall", "--python", str(python_bin), *broken], lambda _line: None)
    return True


def install(python_bin: Path, repo_dir: Path, req_name: str, extras: list[str], output: str,
            run: Callable[[list[str], Callable[[str], None]], int], log: Callable[[str], None],
            unusable: Callable[[str], bool] = lambda _n: False,
            recover: Callable[[str], Optional[bool]] = lambda _out: None) -> Optional[bool]:
    """True: kuruldu. False: kullanici durdurdu. None: bu yol uygulanamadi, cagiran eski esnek kuruluma doner.
    `recover`: dusen turun ciktisina sabit gevsetmeyen bir care (Fix #655); None disindaki sonucu kesindir."""
    req_file = repo_dir / req_name
    reqs = requirements(req_file, repo_dir)
    failed = failed_packages(output)
    if not failed or not shutil.which("uv") or not any(_is_pin(s) for n, (_, s) in reqs.items() if n not in failed):
        return None
    override = repo_dir / ".venv" / OVERRIDE_NAME
    levels = {n: SKIP for n in reqs if unusable(n)}
    for _ in range(MAX_ROUNDS):
        levels = {**levels, **{n: levels.get(n, 0) + 1 for n in failed}}
        if any(level > SKIP for level in levels.values()):
            return None
        lines = override_lines(levels, reqs)
        try:
            override.parent.mkdir(parents=True, exist_ok=True)
            override.write_text("\n".join(lines) + "\n", encoding="utf-8")
            text = req_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return None
        log(f"[RETRY] Yalnız kurulamayan paketlerin sabiti gevşetiliyor, ötekiler kalıyor (Fix #623): {', '.join(lines)}")
        seen: list[str] = []
        rc = run(_command(python_bin, req_name, extras, override, levels, text), seen.append)
        if rc == 0:
            if skipped := [n for n, level in levels.items() if level >= SKIP]:
                needed = [n for n in skipped if not unusable(n)]  # dagitima bagli paket (#299) esnek yolda da kurulmaz
                if needed and _drop_broken(python_bin, needed, run, log):
                    return None
                log(f"[WARN] Skipped incompatible package: {', '.join(skipped)}")
            return True
        if rc < 0 or rc == 15:
            return False
        if (recovered := recover("\n".join(seen))) is not None:
            return recovered
        failed = failed_packages("\n".join(seen))
        if not failed:
            return None
    return None
