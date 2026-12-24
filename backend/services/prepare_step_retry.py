"""Fix #577: uygulama once calistirilmasi gereken KENDI alt komutunu soyleyip cikti -> o komut bir kez kosulur.

Kanit (olioDuan/CiteDeck 4c206d0): `error: No index at ...\\default_faiss. Run `citedeck index` first.`; kosan komut
`citedeck serve ...`. Alt komut depodaki ornek belgelerden dizin kurar, dis hesap istemez.
Kural: onerilen komut, calisan konsol betiginin (ya da `python -m paket`in) AYNISI olmali; yalniz duz alt komut sozcukleri
(bayrak, yol, kabuk isareti yok); silen, yayimlayan ya da giris isteyen alt komutlar kosulmaz.
"""
import re
from typing import Optional

RETRY_KEY = "prepare_step_retry"
MAX_STEPS = 2
TIMEOUT_S = 420.0
_LINE = re.compile(r"\b[Rr]un:? [`'\"]([^`'\"]+)[`'\"] (?:first|before)\b")
_WORD = re.compile(r"[a-z][a-z0-9_:-]*")
_REFUSED = re.compile(r"delete|drop|remove|destroy|reset|purge|clean|wipe|log-?in|auth|deploy|publish|push|release|upload|"
                      r"uninstall|upgrade", re.IGNORECASE)


def _program(cmd: list[str]) -> list[str]:
    """`citedeck serve` -> [citedeck]; `python -m citedeck serve` -> [python, -m, citedeck]."""
    return cmd[:3] if len(cmd) > 2 and cmd[0] in ("python", "python3") and cmd[1] == "-m" else cmd[:1]


def plan(run: dict, lines, run_command: str) -> Optional[str]:
    """Bir kez kosulacak hazirlik komutu ya da None; donerse `run[RETRY_KEY]` yazilir."""
    tried = list(run.get(RETRY_KEY) or [])
    program = _program((run_command or "").split())
    if not program or len(tried) >= MAX_STEPS:
        return None
    for line in reversed([str(x) for x in (lines or ())][-15:]):
        m = _LINE.search(line)
        if not m:
            continue
        words = m.group(1).split()
        said = _program(words)
        steps = words[len(said):]
        if said[-1] != program[-1] or not 1 <= len(steps) <= 2 or not all(_WORD.fullmatch(s) for s in steps):
            return None
        step = " ".join([*program, *steps])
        if step in tried or any(_REFUSED.search(s) for s in steps) or run_command.startswith(step):
            return None
        run[RETRY_KEY] = [*tried, step]
        return step
    return None
