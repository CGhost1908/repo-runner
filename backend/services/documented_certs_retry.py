"""Fix #844: uygulama sertifika dosyasi bulamadigi icin kapaniyor, README ise onu ureten depo betigini adimiyla veriyor.

Kanit (qarax/qarax cbbe641): `Failed to load the node TLS files: failed to read /etc/qarax/node-tls/ca-cert.pem: No such file
or directory`; README: `scripts/gen-node-tls.sh ./node-tls 10.0.0.42 ...`, `install -d -m 700 /etc/qarax/node-tls`,
`cp node-tls/control-plane/* /etc/qarax/node-tls/`. Sertifikalar yereldir (kendi CA'si), insan girdisi gerekmez.
Kural: gunlukte eksik olan mutlak klasor adi belgedeki bir kod blogunda geciyorsa o blogun yalniz su satirlari kosulur:
depoda duran ve `openssl` cagiran betik, o klasoru acan `install -d`/`mkdir`, o klasore yapilan `cp`. ssh/scp ve digerleri
atlanir. Betik kapsayicinin gecici klasorunde calisir; ana makineye anahtar yazilmaz. Kosu basina bir kez.
"""
import posixpath
import re
from pathlib import Path
from typing import Optional

from backend.services.stack_info import read_text_any

RETRY_KEY = "documented_certs_retry"
TAIL_LINES = 40
WORK_DIR = "/tmp/rr-certs"
_FILE = r"(/[\w./-]+)/[\w.-]+\.(?:pem|crt|cer|key)\b"
_MISSING = re.compile(rf"{_FILE}[^\n]{{0,20}}(?:No such file|no such file|not found)|(?:No such file|no such file|ENOENT)[^\n]{{0,80}}?{_FILE}")
_BLOCK = re.compile(r"^```[a-z]*\s*\n(.*?)^```", re.M | re.S)
_SAFE = re.compile(r"[\w./*:=-]+(?: [\w./*:=-]+)*")
_SHELL = re.compile(r'\bsh -c "')
_DOCS = ("README.md", "readme.md", "INSTALL.md", "docs/INSTALL.md", "docs/README.md", "docs/DEVELOPMENT.md")


def missing_dir(lines) -> Optional[str]:
    """Son satirlarda eksik oldugu soylenen sertifika dosyasinin mutlak klasoru (deponun kendi klasoru haric)."""
    for line in reversed([str(x) for x in lines or []][-TAIL_LINES:]):
        if m := _MISSING.search(line):
            folder = posixpath.normpath(m.group(1) or m.group(2))
            return None if folder == "/app" or folder.startswith("/app/") else folder
    return None


def _script(word: str, repo_dir: Path) -> Optional[str]:
    rel = posixpath.normpath(word)
    path = repo_dir / rel
    if not rel.endswith(".sh") or rel.startswith(("/", "..")) or not path.is_file() or path.is_symlink():
        return None
    return rel if "openssl" in read_text_any(path) else None


def steps(repo_dir: Path, folder: str) -> list[str]:
    """Belgedeki blogun kosulacak satirlari; betik ve klasore kopyalama birlikte yoksa bos."""
    for name in _DOCS:
        doc = repo_dir / name
        for block in _BLOCK.findall(read_text_any(doc)) if doc.is_file() else []:
            found, made, copied = [], False, False
            for line in (x.strip() for x in block.splitlines()):
                words = line.split()
                if not _SAFE.fullmatch(line) or ".." in line:
                    continue
                if script := _script(words[0], repo_dir):
                    found.append(" ".join([f"sh /app/{script}", *words[1:]]))
                    made = True
                elif words[0] in ("install", "mkdir", "cp") and posixpath.normpath(words[-1]) == folder and (
                        words[0] != "install" or "-d" in words):
                    found.append(line)
                    copied = copied or (made and words[0] == "cp")
            if copied:
                return found
    return []


def plan_retry(run: dict, lines, svc: dict, repo_dir: Path) -> Optional[dict]:
    command = svc.get("run_command") or ""
    if run.get(RETRY_KEY) or not command.startswith("docker run ") or not _SHELL.search(command):
        return None
    folder = missing_dir(lines)
    found = steps(repo_dir, folder) if folder else []
    if not found:
        return None
    run[RETRY_KEY] = True
    prelude = f"(mkdir -p {WORK_DIR} && cd {WORK_DIR} && {' && '.join(found)}) && "
    return {**svc, "install_command": None, "run_command": _SHELL.sub(lambda m: m.group(0) + prelude, command, count=1)}
