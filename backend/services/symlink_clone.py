"""Fix #539: Git sembolik baglari Windows klonunda duz metin dosyasi olur; kaynak konteynerin dosya sisteminde klonlanir.

Kanit (ElixirTeSS/TeSS 132ac7d): `app/assets/images/themes/{default,blue,green,space}` git'te mod 120000 (bag); Windows'ta
hedef yolunu yazan kucuk metin dosyasi kalir ve klasor `-v ...:/app` ile baglaninca da oyle durur. Rails sayfasi
`The asset "themes/default/icons/events-icon.svg" is not present in the asset pipeline` ile 500 verir.
Kural: `docker run -v <repo>:/app ... sh -c "<betik>"` komutunda, depoda mod 120000 olup calisma agacinda duz dosya kalan ve
hedefi depo icinde kalan bag varsa depo salt okunur baglanir, ayni commit konteynerde klonlanir; Repo Runner'in hazirladigi
(izlenmeyen/degisen) dosyalar klona geri kopyalanir. Belge/arac baglari (CLAUDE.md, AGENTS.md, docs/, .claude/, .github/) ve
depo disini gosteren baglar sayilmaz. Sinyal yoksa komut AYNEN doner (None).
"""
import posixpath
import re
import subprocess
from pathlib import Path
from typing import Optional

SOURCE = "/rr-src"
_SAFE = re.compile(r"^[A-Za-z0-9_./@+-]+$")
_DOC_DIRS = {"docs", "doc", ".claude", ".github", ".gitlab", ".vscode", ".idea"}
_DOC_FILES = {"claude.md", "agents.md", "gemini.md", "readme.md", "license", "license.md"}
_HEAVY = {"node_modules", "tmp", "log", "vendor", ".bundle", ".git", "storage", "coverage"}
MAX_COPIES = 200


def _git(repo_dir: Path, *args: str) -> list[str]:
    try:
        out = subprocess.run(["git", "-C", str(repo_dir), *args], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    return [x for x in out.stdout.decode("utf-8", "ignore").split("\0") if x] if out.returncode == 0 else []


def flattened_links(repo_dir: Path) -> list[str]:
    """Mod 120000 izlenen, calisma agacinda duz dosya olan ve hedefi depo icinde kalan baglarin yollari."""
    found = []
    for entry in _git(repo_dir, "ls-files", "-s", "-z"):
        mode, _, rest = entry.partition(" ")
        path = rest.partition("\t")[2]
        parts = path.split("/")
        if mode != "120000" or not path or parts[0].lower() in _DOC_DIRS or parts[-1].lower() in _DOC_FILES:
            continue
        f = repo_dir / path
        try:
            if f.is_symlink() or not f.is_file() or f.stat().st_size > 1024:
                continue
            target = f.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            continue
        joined = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
        if target and "\n" not in target and not target.startswith("/") and not joined.startswith(".."):
            found.append(path)
    return found


def _copies(repo_dir: Path, skip: set[str]) -> list[str]:
    """Repo Runner'in hazirladigi, commit'te olmayan dosyalar (.env, config/*.yml ...): izlenmeyen + degisen."""
    paths = [*_git(repo_dir, "ls-files", "-z", "-o"), *_git(repo_dir, "ls-files", "-z", "-m")]
    keep = [p for p in dict.fromkeys(paths) if p not in skip and _SAFE.match(p) and not _HEAVY & set(p.split("/"))
            and (repo_dir / p).is_file() and not (repo_dir / p).is_symlink()]
    return keep[:MAX_COPIES]


def rewrite(cmd: list[str], repo_dir: Path) -> list[str]:
    """`docker run -v <repo_dir>:/app -w /app... sh -c <betik>` komutunu konteynerde klonlayan hale cevirir; sinyal yoksa cmd."""
    if len(cmd) < 6 or cmd[0] != "docker" or cmd[-3:-1] != ["sh", "-c"] or "-v" not in cmd or "-w" not in cmd:
        return cmd
    from backend.services.build_volumes import without_app_volumes
    original, cmd = cmd, without_app_volumes(cmd)  # Fix #762: /app icindeki birim klonu engeller, bagin sirasini degistirir
    try:
        vi, wi = cmd.index("-v"), cmd.index("-w")
        host, _, dest = cmd[vi + 1].rpartition(":")
        workdir = cmd[wi + 1]
        if dest != "/app" or not (workdir == "/app" or workdir.startswith("/app/")) or not _SAFE.match(workdir):
            return original
        if Path(host).resolve() != Path(repo_dir).resolve():
            return original
    except (IndexError, OSError, ValueError):
        return original
    if not (repo_dir / ".git").exists() or (repo_dir / ".gitmodules").is_file():
        return original
    links = flattened_links(repo_dir)
    if not links:
        return original
    copies = "".join(f"cp --parents {p} /app/ && " for p in _copies(repo_dir, set(links)))
    clone = (f"(command -v git > /dev/null || (apt-get update && apt-get install -y --no-install-recommends git)) && "
             f"git config --global --add safe.directory '*' && git clone -q {SOURCE} /app && "
             f"{'cd ' + SOURCE + ' && ' + copies if copies else ''}cd {workdir} && ")
    out = list(cmd)
    out[vi + 1], out[wi + 1] = f"{host}:{SOURCE}:ro", "/"
    out[-1] = f"{clone}{{ {cmd[-1]}; }}"
    return out
