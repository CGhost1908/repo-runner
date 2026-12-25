"""Fix #688: Node betikleri `cargo` cagiran deponun, iki araci birlikte kuran KENDI Dockerfile'i.

Imza (kromatv/kroma): `bun run dev` -> `server/dev.ts` -> `['cargo', 'run']`. #227'nin `node:24` kapsayicisinda Rust yoktur.
Araca Rust eklemek yetmez: gelistirme komutu uc sunucu acar, kapsayicidan yalniz biri yayimlanir. Deponun `server/Dockerfile`i
iki asamada derleyip tek portta sunar. Kosullar: betik zinciri cargo'ya variyor; Dockerfile Node ve Rust asamasi, EXPOSE
tasiyor, gizli deger istemiyor ve kopyaladigi her sey depo kokunde var (baglam boylece tahmin edilmez).
"""
import json
import re
from pathlib import Path
from typing import Optional

from backend.services.stack_info import REPO_SKIP_DIRS, read_text_any

_RUN = re.compile(r"\b(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?([\w:.-]+)")
_FILE = re.compile(r"(?<![\w./-])((?:\./)?[\w-][\w./-]*\.(?:[cm]?[jt]s|sh))\b")
_CARGO_SHELL = re.compile(r"(?:^|[;&|(\"'\s])cargo\s+(?:run|build|watch)\b")
_CARGO_SPAWN = re.compile(r"""['"`]cargo['"`]|['"`]cargo (?:run|build|watch)\b""")
_NODE_STAGE = re.compile(r"^FROM\s+(?:--\S+\s+)?\S*(?:node|bun)[:@]|^RUN\s.*\b(?:npm|pnpm|yarn|bun)\s+(?:install|ci)\b", re.I | re.M)
_RUST_STAGE = re.compile(r"^FROM\s+(?:--\S+\s+)?\S*rust[:@]|^RUN\s.*\bcargo\s+(?:build|install)\b", re.I | re.M)
_EXPOSE = re.compile(r"^EXPOSE\s+(\d{2,5})\b", re.I | re.M)
_COPY = re.compile(r"^(?:COPY|ADD)\s+(.+)$", re.I | re.M)
_SAFE_PATH = re.compile(r"[\w./-]+")
MAX_STEPS = 20


def _read(path: Path) -> str:
    try:
        return read_text_any(path)[:200_000] if path.is_file() and not path.is_symlink() else ""
    except OSError:
        return ""


def needs_cargo(repo_dir: Path, run_command: str) -> bool:
    """Komutun package.json betik zinciri (ve cagirdigi depo dosyalari) `cargo` calistiriyor mu?"""
    try:
        scripts = json.loads(_read(repo_dir / "package.json") or "{}").get("scripts") or {}
    except (ValueError, AttributeError):
        return False
    pending, seen = [run_command], set()
    while pending and len(seen) < MAX_STEPS:
        text = pending.pop()
        if text in seen:
            continue
        seen.add(text)
        if _CARGO_SHELL.search(text):
            return True
        if any(_CARGO_SPAWN.search(_read(repo_dir / name)) for name in _FILE.findall(text) if ".." not in name):
            return True
        pending += [str(scripts[name]) for name in _RUN.findall(text) if name in scripts]
    return False


def _in_repo(repo_dir: Path, source: str) -> bool:
    path = source.removeprefix("./").lstrip("/")
    if "$" in path or ".." in path:
        return False
    return any(repo_dir.glob(path)) if "*" in path else (repo_dir / path).exists()


def _copies_exist(repo_dir: Path, text: str) -> bool:
    for args in _COPY.findall(text):
        words = args.split()
        if any(w.startswith("--from") for w in words):
            continue
        sources = [w for w in words if not w.startswith("--")][:-1]
        if not sources or not all(_in_repo(repo_dir, s) for s in sources):
            return False
    return True


def _image(repo_dir: Path) -> Optional[tuple[str, int]]:
    """(depo kokune gore Dockerfile yolu, port): kokte ya da bir alt klasorde, ilk uyan."""
    try:
        folders = [repo_dir, *sorted(d for d in repo_dir.iterdir() if d.is_dir() and not d.is_symlink()
                                     and d.name not in REPO_SKIP_DIRS and not d.name.startswith("."))]
    except OSError:
        return None
    for folder in folders:
        text = _read(folder / "Dockerfile").replace("\r\n", "\n").replace("\\\n", " ")
        rel, port = (folder / "Dockerfile").relative_to(repo_dir).as_posix(), _EXPOSE.search(text)
        if (port and _NODE_STAGE.search(text) and _RUST_STAGE.search(text) and "type=secret" not in text
                and _SAFE_PATH.fullmatch(rel) and _copies_exist(repo_dir, text)):
            return rel, int(port.group(1))
    return None


def plan(svc: dict, repo_dir: Path) -> Optional[dict]:
    """Servisin deponun imajiyla kurulan hali ya da None."""
    if svc.get("working_dir") not in (None, "", ".") or not needs_cargo(repo_dir, svc.get("run_command") or ""):
        return None
    found = _image(repo_dir)
    if found is None:
        return None
    dockerfile, app_port = found
    tag = "rr_" + re.sub(r"[^a-z0-9]", "", repo_dir.name.lower())[:30]
    return {**svc, "framework": "dockerfile", "install_command": f"docker build -t {tag} -f {dockerfile} .",
            "run_command": f"docker run --rm --name {tag}_{svc['port']} -p {svc['port']}:{app_port} -e PORT={app_port} {tag}"}
