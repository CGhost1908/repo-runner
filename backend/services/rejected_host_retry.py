"""Fix #799: uygulama eklenen `--host` secenegini tanimayip cikarsa ayni komut o secenek olmadan bir kez yeniden denenir.

Kanit (mx-space/core 89178f3): `dev` betigi `node scripts/dev-runner.mjs`; verilen secenekler sunucunun kendi ayristiricisina gidiyor:
`error: unknown option '--host'`, `(Did you mean --port?)`. Port secenegi taniniyor, yalniz `--host` fazlaydi.
Yalniz Repo Runner'in ekledigi `--host 0.0.0.0` kaldirilir; komutta o yoksa kural calismaz.
"""
import re
from typing import Optional

RETRY_KEY = "rejected_host_retry"
_SIGNATURE = re.compile(r"\b(?:unknown|unrecognized|invalid) (?:option|argument|flag)s?:?\s*[`'\"]?--host\b", re.I)
_ADDED = re.compile(r"\s--host[= ]0\.0\.0\.0(?=[\s\"')]|$)")
_EMPTY_SEPARATOR = re.compile(r"\s--(?=\s*(?:[\"')]|$))")  # yalniz --host tasiyan `-- ` bos kalir


def plan_retry(run: dict, lines, svc: dict) -> Optional[dict]:
    command = svc.get("run_command") or ""
    if run.get(RETRY_KEY) or not _ADDED.search(command) or not any(_SIGNATURE.search(str(line)) for line in lines):
        return None
    run[RETRY_KEY] = True
    return {**svc, "install_command": None, "run_command": _EMPTY_SEPARATOR.sub("", _ADDED.sub("", command))}
