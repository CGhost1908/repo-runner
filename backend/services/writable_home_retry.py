"""Fix #819: deponun imajindaki kullanicinin ev klasoru yoksa uygulama gecici bir ev klasoruyle bir kez yeniden denenir.

Kanit (davefx/clipboardwire 6da2257): Dockerfile `useradd -M` ile ev klasoru olmayan `cw` kullanicisini aciyor; `clipboardwire serve`
gunluk klasorunu evinde yaratamayip cikiyor (`failed to create log directory ... Permission denied`). Kapsayicida /tmp her
kullaniciya aciktir ve kapsayiciyla birlikte silinir. Ileti ev disindaki bir yolu (or. `/data`) aniyorsa kural calismaz.
"""
import re
from typing import Optional

RETRY_KEY = "writable_home_retry"
TAIL_LINES = 40
_DENIED = re.compile(r"permission ?denied|EACCES", re.I)
_CREATE = re.compile(r"\b(?:mkdir|(?:create|creating|make|making)\b.{0,40}\b(?:dir|directory|folder))\b", re.I)
_PATH = re.compile(r"(?<![\w./-])/[\w.@-]+(?:/[\w.@-]+)*")
_HOME = re.compile(r"/(?:home/|root/|nonexistent|\.)")
_SOURCE = re.compile(r"\.(?:rs|go|py|js|mjs|cjs|ts|rb|java|php)$")


def _home_problem(line: str) -> bool:
    if not (_DENIED.search(line) and _CREATE.search(line)):
        return False
    paths = [p for p in _PATH.findall(line) if not _SOURCE.search(p)]
    return all(_HOME.match(p) for p in paths)


def plan_retry(run: dict, lines, svc: dict) -> Optional[dict]:
    command = svc.get("run_command") or ""
    if run.get(RETRY_KEY) or not command.startswith("docker run ") or re.search(r"\s-e HOME=", command):
        return None
    if not any(_home_problem(str(x)) for x in list(lines or [])[-TAIL_LINES:]):
        return None
    run[RETRY_KEY] = True
    return {**svc, "install_command": None, "run_command": command.replace("docker run ", "docker run -e HOME=/tmp ", 1)}
