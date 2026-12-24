"""Fix #440: ana depo eksiksiz indi ama bir alt modul alinamadi -> klon o alt modul olmadan kullanilir.

Imza (myokoym/aozorasearch, results.jsonl 41ae84a): `remote: Repository not found.` ardindan
`fatal: clone of '...' into submodule path '...' failed`. git bu durumda ana depoyu diskte birakir ama sifirdan
farkli kodla cikar ve kalan alt modulleri de birakir; tum repo "clone_failed" sayiliyordu.

Kural yalniz ana deponun calisma agaci HEAD ile eksiksizse devreye girer; alinabilen diger alt moduller tek tek
indirilir. Eksik alt moduller proje bilgisine yazilir ve calistirma gunlugunde bildirilir (sessizce yutulmaz).
"""
import re
import subprocess
from pathlib import Path
from typing import Optional

SUBMODULE_TIMEOUT = 300  # s, alt modul basina
META_KEY = "missing_submodules"
_FAILURE = re.compile(r"into submodule path '[^']*' failed|Failed to clone '[^']*'\. Retry scheduled"
                      r"|Failed to recurse into submodule path|Unable to (?:checkout|fetch) .*in submodule path"
                      r"|in submodule path '[^']*', but it did not contain", re.IGNORECASE)
_PROGRESS = re.compile(r"^(?:remote: )?[A-Z][\w ]*:\s+\d+% \(\d+/\d+\)")


def is_submodule_failure(stderr: str) -> bool:
    return bool(_FAILURE.search(stderr or ""))


def strip_progress(stderr: str) -> str:
    """git ilerleme satirlari (`Updating files:  13% (637/4684)`) atilir; asil hata satiri kayitta kesilmesin."""
    return "\n".join(ln for ln in re.split(r"[\r\n]+", stderr or "") if ln.strip() and not _PROGRESS.match(ln)).strip()


def _git(target_dir: Path, env: dict, *args: str) -> Optional[str]:
    """Basarili git ciktisi; hata ya da sure asimi None."""
    try:
        res = subprocess.run(["git", *args], capture_output=True, encoding="utf-8", errors="replace", check=False,
                             timeout=SUBMODULE_TIMEOUT, stdin=subprocess.DEVNULL, env=env, cwd=str(target_dir))
    except (OSError, subprocess.SubprocessError):
        return None
    return (res.stdout or "") if res.returncode == 0 else None


def recover_without_submodules(target_dir: Path, env: dict) -> Optional[list[str]]:
    """Alinamayan alt modul yollari; ana depo eksikse None (klon gercekten basarisiz)."""
    if not (target_dir / ".git").exists() or not (target_dir / ".gitmodules").is_file():
        return None
    deleted = _git(target_dir, env, "diff", "--name-only", "--diff-filter=D", "--ignore-submodules=all", "HEAD")
    if deleted is None or deleted.strip():
        return None
    listed = _git(target_dir, env, "config", "-z", "-f", ".gitmodules", "--get-regexp", r"^submodule\..*\.path$")
    paths = [entry.split("\n", 1)[1] for entry in (listed or "").split("\0") if "\n" in entry]
    # --force: ilk klon bu alt modulu indirip dosyalarini acmadan durmus olabilir; commit ayni oldugu icin
    # duz `update` hicbir sey yapmaz ve klasor bos kalir.
    update = ("submodule", "update", "--init", "--recursive", "--force", "--depth", "1", "--")
    return [p for p in paths if _git(target_dir, env, *update, p) is None]
