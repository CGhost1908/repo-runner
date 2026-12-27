"""Fix #921: Dockerfile, derlemenin okudugu bir depo dosyasini kopyalamamis -> gecici kopyada eksik COPY, tek deneme.

Kanit (ChurtLabs/FlintTrade d7921a4): `crates/core` icindeki include_str! `packages/core/core/src/flinttrade_core/data/*.json`
okur; `native-builder` asamasi o klasoru kopyalamaz: "couldn't read `...`: No such file or directory". Dosya depoda vardir.
Kural: hatadaki yol asamanin WORKDIR'ine gore depoda git'in izledigi bir dosyaysa, klasoru dusen adimin hemen onunde ayni yola
kopyalanir (ayni klasordeki oteki eksikler ikinci bir tur istemesin). Depo disina cikan yol, degiskenli WORKDIR ve izlenmeyen
dosya (ornegin .env) sayilmaz. Depodaki Dockerfile'a yazilmaz (#581 ile ayni yol).
"""
import json
import posixpath
import re
from pathlib import Path
from typing import Optional

from backend.services import dockerfile_lib_retry as lib_retry
from backend.services.symlink_clone import _git

RETRY_KEY = "dockerfile_missing_copy"
MAX_FOLDERS = 5
_MISSING = (
    re.compile(r"couldn't read [`'\"]([^`'\"]+)[`'\"]: No such file or directory"),  # rustc include_str!/include_bytes!
    re.compile(r"failed to read [`'\"]([^`'\"]+)[`'\"]"),  # cargo: eksik uye Cargo.toml
    re.compile(r"ENOENT: no such file or directory, open '([^']+)'"),  # node
    re.compile(r"error TS5083: Cannot read file '([^']+)'"),
    re.compile(r"No such file or directory: '([^']+)'"),  # python
    re.compile(r"cannot stat '([^']+)': No such file or directory"),  # cp
)
_WORKDIR = re.compile(r"^\s*WORKDIR\s+(\S+)\s*$", re.IGNORECASE)


def _workdir(rows: list[str], failed: int) -> Optional[str]:
    """Dusen satirin asamasinda gecerli WORKDIR; belirsizse None."""
    start = next((i for i in range(failed - 1, -1, -1) if lib_retry._FROM.match(rows[i])), None)
    if start is None:
        return None
    here = ""
    for row in rows[start:failed - 1]:
        if m := _WORKDIR.match(row):
            here = posixpath.join(here, m.group(1).strip("\"'"))
    return here if here.startswith("/") and "$" not in here else None


def _folders(items: list[str], workdir: str, repo_dir: Path) -> list[str]:
    """Kopyalanacak depo yollari: eksik dosyanin klasoru, kokteki dosyada dosyanin kendisi."""
    found: list[str] = []
    for path in (m.group(1) for line in items for rule in _MISSING if (m := rule.search(line))):
        full = posixpath.normpath(posixpath.join(workdir, path))
        rel = posixpath.relpath(full, workdir)
        if rel.startswith("..") or not (repo_dir / rel).is_file() or not _git(repo_dir, "ls-files", "-z", "--", rel):
            continue
        target = posixpath.dirname(rel) or rel
        if target not in found:
            found.append(target)
    return found


def plan_retry(run: dict, lines, svc: dict, repo_dir: Path, base: Optional[Path] = None) -> Optional[tuple[dict, list[str]]]:
    """(yeni servis, kopyalanan yollar) ya da None. Donerse kopya yazilmis ve `run[RETRY_KEY]` dolmustur."""
    build = lib_retry._BUILD.match(str(svc.get("install_command") or ""))
    if build is None or run.get(RETRY_KEY):
        return None
    items = lib_retry._last_build(lines)
    failed = next((int(m.group(1)) for x in items if (m := lib_retry._FAILED_LINE.match(x))), None)
    target = (base or Path.home() / ".repo-runner" / "dockerfiles") / build.group(1) / "Dockerfile"
    try:
        rows = (repo_dir / "Dockerfile").read_text(encoding="utf-8").splitlines()
        if failed is None or failed > len(rows) or (workdir := _workdir(rows, failed)) is None:
            return None
        folders = _folders(items, workdir, repo_dir)
        if not folders or len(folders) > MAX_FOLDERS:
            return None
        steps = [f"COPY {json.dumps([f, posixpath.join(workdir, f)])}" for f in folders]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join([*rows[:failed - 1], *steps, *rows[failed - 1:]]) + "\n", encoding="utf-8", newline="\n")
    except (OSError, UnicodeDecodeError):
        return None
    run[RETRY_KEY] = folders
    return {**svc, "install_command": f'docker build -t {build.group(1)} -f "{target.as_posix()}" .'}, folders
