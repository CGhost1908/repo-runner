"""Fix #530: yalniz buyuk-kucuk harfle ayrilan adlar Windows klasorunde cakisir; kaynak konteynerin kendi dosya sistemine alinir.

Kanit (green-ecolution/green-ecolution 380951c): `./Bins` -> Bins.tsx yerine `bins.ts` bulunuyor (`error TS1261/TS1149 ...
differs from file name ... only in casing`, `"./Bins" has no exported member 'Bins'`). Windows klasoru konteynere baglaninca
da arama harf duyarsiz kalir. Bu yuzden depo salt okunur baglanir ve AYNI commit konteyner icinde klonlanir.
Agacta tam yol cakismasi varsa git Windows'ta dosyalardan birini zaten yazamamistir; klon onu da geri getirir.
Commit'te olmayan tek girdi, Repo Runner'in hazirladigi `.env` dosyalaridir; onlar kopyalanir.
"""
import re
import subprocess
from pathlib import Path
from typing import Optional

SIGNATURE = re.compile(r"error TS(?:1149|1261): [^\n]*differs from")
_MOUNT = re.compile(r'-v "([^"]+):/app" -w (/app\S*) ')
_ENV_NAME = re.compile(r"^\.env(?:\.[A-Za-z0-9_-]+)*$")
_SAFE = re.compile(r"^[A-Za-z0-9_./@+-]+$")
SOURCE = "/rr-src"


def _git_files(repo_dir: Path, *args: str) -> list[str]:
    if not (repo_dir / ".git").exists():
        return []
    try:
        out = subprocess.run(["git", "-C", str(repo_dir), "ls-files", "-z", *args], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return []
    return [x for x in out.stdout.decode("utf-8", "ignore").split("\0") if x] if out.returncode == 0 else []


def tree_collides(repo_dir: Path) -> bool:
    """Izlenen iki yol yalniz harf buyuklugunde mi ayriliyor?"""
    files = _git_files(repo_dir)
    return len({f.casefold() for f in files}) < len(files)


def _env_files(repo_dir: Path, wd: str) -> list[str]:
    found = []
    for rel in dict.fromkeys(["", wd]):
        base = repo_dir / rel
        for f in sorted(base.glob(".env*")) if base.is_dir() else []:
            path = f"{rel}/{f.name}".lstrip("/")
            if f.is_file() and not f.is_symlink() and _ENV_NAME.match(f.name) and _SAFE.match(path):
                found.append(path)
    return found


def clone_inside(run_command: str, repo_dir: Path) -> Optional[str]:
    """`-v "repo:/app"` baglayan docker komutunu, repoyu salt okunur baglayip konteynerde klonlayan komuta cevirir."""
    m = _MOUNT.search(run_command)
    if not m or not (repo_dir / ".git").exists() or (repo_dir / ".gitmodules").is_file() or 'sh -c "' not in run_command:
        return None
    wd = m.group(2)[len("/app"):].strip("/")
    if wd and not _SAFE.match(wd):
        return None
    copies = "".join(f"cp {SOURCE}/{f} /app/{f} && " for f in _env_files(repo_dir, wd))
    clone = f"git config --global --add safe.directory '*' && git clone -q {SOURCE} /app && {copies}cd {m.group(2)} && "
    before = re.sub(r"-v /app\S*/node_modules ", "", run_command[:m.start()])  # Fix #760: bos olmayan /app'e klonlanamaz
    out = before + f'-v "{m.group(1)}:{SOURCE}:ro" -w / ' + run_command[m.end():]
    head, sep, script = out.partition('sh -c "')
    return f'{head}{sep}{clone}{{ {script[:-1]}; }}"' if script.endswith('"') else None
