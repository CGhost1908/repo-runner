"""Fix #855: sunucu, systemd disinda acilinca `--foreground` isteyip cikarsa ayni komut o secenekle bir kez yeniden denenir.

Kanit (intelligentwolf/WolfStack 3067b38): `cargo run` derledi, program yardim metnini basip 1 koduyla cikti:
`no systemd — pass --foreground, after stopping the service.` ve `--foreground  Run the daemon in the foreground ...`.
Kapsayicida systemd yoktur, sureci Runner izler: secenek tam bu durum icindir. Iki satir da gerekir: programin acik istegi
ve secenegin yardimdaki tanimi. Yalniz komutun son adimi dogrudan programi baslatiyorsa (cargo run, go run, ./dosya) eklenir.
"""
import re
from typing import Optional

RETRY_KEY = "foreground_flag_retry"
FLAG = "--foreground"
_ASKED = re.compile(r"\b(?:pass|use|add|with|specify|requires?)\s+[`'\"]?--foreground(?![\w-])", re.IGNORECASE)
_DECLARED = re.compile(r"^\s*(?:-\w,\s*)?--foreground(?:\s|$)")
_COMMAND = re.compile(r"(?P<head>.*(?:&&|;|\bsh -c [\"'])\s*|)(?P<step>[^;&|]*?)(?P<quote>[\"']?)\s*", re.DOTALL)
_DIRECT = re.compile(r"(?:\w+=\S+\s+)*(?:go run|\./)")
_CARGO = re.compile(r"(?:\w+=\S+\s+)*cargo run\b")


def _with_flag(command: str) -> Optional[str]:
    match = _COMMAND.fullmatch(command)
    step = match["step"].strip() if match else ""
    if FLAG in step or not (_CARGO.match(step) or _DIRECT.match(step)):
        return None
    separator = " --" if _CARGO.match(step) and " -- " not in f"{step} " else ""
    return f"{match['head']}{step}{separator} {FLAG}{match['quote']}"


def plan_retry(run: dict, lines, svc: dict) -> Optional[dict]:
    text = [str(line) for line in lines or ()]
    if run.get(RETRY_KEY) or not any(map(_ASKED.search, text)) or not any(map(_DECLARED.match, text)):
        return None
    command = _with_flag(str(svc.get("run_command") or ""))
    if command is None:
        return None
    run[RETRY_KEY] = True
    return {**svc, "install_command": None, "run_command": command}
