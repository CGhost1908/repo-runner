"""Fix #156: go.sum eksik/kismi ise `go mod download` yetmez (`missing go.sum entry`), `go mod tidy` gerekir.

MQEnergy/go-skeleton: .gitignore `/go.sum` satiri yuzunden go.sum depoda yok; `go mod download` go.sum yazmaz ve
`go run` "missing go.sum entry for module providing package ..." ile durur. Karar yalniz dosyalari okur (yan etkisiz).
"""
import re
from pathlib import Path

_MAX_BYTES = 2_000_000


def _read(path: Path) -> str:
    try:
        if path.is_file() and path.stat().st_size <= _MAX_BYTES:
            return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        pass
    return ""


def _tokens(line: str) -> list[str]:
    """Yorumsuz (`// indirect` dahil) satirin belirteclerini dondurur; tirnakli yollar acilir."""
    line = line.split("//", 1)[0]
    return [t.strip('"`') for t in line.split()]


def _directives(text: str, name: str) -> list[list[str]]:
    """go.mod'daki `name` yonergelerinin (tek satirlik ve blok) belirtec listeleri (yonerge adi haric)."""
    out: list[list[str]] = []
    in_block = False
    for raw in text.splitlines():
        toks = _tokens(raw)
        if not toks:
            continue
        if in_block:
            if toks[0] == ")":
                in_block = False
            else:
                out.append(toks)
            continue
        if toks[0] != name:
            continue
        rest = toks[1:]
        if rest and rest[0] == "(":
            in_block = True
            if len(rest) > 1 and rest[-1] != ")":
                out.append(rest[1:])
            elif len(rest) > 1:  # `require ( a v )` tek satirda
                in_block = False
                out.append(rest[1:-1])
        elif rest:
            out.append(rest)
    return out


def _is_local_path(target: str) -> bool:
    return target.startswith(("./", "../", "/", ".\\", "..\\", "\\")) or bool(re.match(r"^[A-Za-z]:[\\/]", target)) \
        or target in (".", "..")


def _sum_entries(*texts: str) -> set[tuple[str, str]]:
    """go.sum/go.work.sum satirlarindan (modul, surum) kumesi; `/go.mod` ve zip hash'i ayri sayilmaz."""
    seen: set[tuple[str, str]] = set()
    for text in texts:
        for line in text.splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[2].startswith(("h1:", "h2:")):
                seen.add((parts[0], parts[1].removesuffix("/go.mod")))
    return seen


def _vendor_valid(repo_dir: Path) -> bool:
    text = _read(repo_dir / "vendor" / "modules.txt")
    return bool(re.search(r"^# \S+ \S+", text, re.M))


def go_sum_incomplete(repo_dir: Path) -> bool:
    """go.mod'da (yerel yola replace edilmemis) require var ve go.sum (+go.work.sum) bunlardan en az birinin kaydini
    hic icermiyorsa True. Gecerli vendor/modules.txt, require yoklugu ya da tam go.sum -> False (bugunku komut)."""
    mod_text = _read(repo_dir / "go.mod")
    requires = [t for t in _directives(mod_text, "require") if len(t) >= 2]
    if not requires or _vendor_valid(repo_dir):
        return False
    replaces: list[tuple[str, str, str, str]] = []  # (eski, eski surum, yeni, yeni surum)
    for t in _directives(mod_text, "replace"):
        if "=>" not in t:
            continue
        i = t.index("=>")
        left, right = t[:i], t[i + 1:]
        if not left or not right:
            continue
        replaces.append((left[0], left[1] if len(left) > 1 else "", right[0], right[1] if len(right) > 1 else ""))
    have = _sum_entries(_read(repo_dir / "go.sum"), _read(repo_dir / "go.work.sum") if (repo_dir / "go.work").is_file() else "")
    for toks in requires:
        mod, ver = toks[0], toks[1]
        target = (mod, ver)
        for old, old_ver, new, new_ver in replaces:  # surumlu replace once, sonra surumsuz
            if old == mod and old_ver == ver:
                target = None if _is_local_path(new) else (new, new_ver)
                break
        else:
            for old, old_ver, new, new_ver in replaces:
                if old == mod and not old_ver:
                    target = None if _is_local_path(new) else (new, new_ver)
                    break
        if target is None or not target[1]:
            continue
        if target not in have:
            return True
    return False
