"""Fix #256: Next.js CLI'nin tek seferlik yukseltme onerisi: `This command stopped to show the upgrade recommendation. Retry the same command`.

KANIT (salt-okuma, npm registry'den indirilen `next@16.4.2` tarball'u, `package/dist/lib/upgrade/nudge.js`; onir-cms logunda ayni surum):
  * `nudgeUpgradeForAgent`: `allowNudgeRetry(...)` false ise `Error(message)` firlatir (`exitCode: 1`); mesajin ortasinda tam bu cumle vardir.
  * `allowNudgeRetry`: kimlik = sha256(proje + surum + komut + tur). Ilk cagri `<distDir>/cache/next-agentic-upgrade-retries/<kimlik>.json`
    makbuzu yazar ve false doner (komut durur). Ayni kimlikle `RETRY_TTL = 5 * 60 * 1000` (5 dk) icinde ikinci cagri makbuzu
    tuketir ve true doner -> `_log.warn("<ozet> This command is continuing after the upgrade reminder.")` ile komut DEVAM EDER.
  Yani metin tek seferliktir: ayni komut ayni projede hemen yeniden calistirilinca durmaz ve uyari yine gunluge yazilir.
Kural: imza gorulurse AYNI komut bir kez yeniden denenir (`run[RETRY_KEY]`). Ilk uyari gunlukte kalir, silinmez/gizlenmez;
yukseltme (`next upgrade ...`) calistirilmaz, mesajdaki yonergeler uygulanmaz. Guvenlik acigi gercek bir bulgudur: sadece komut surer.
"""
import re
from typing import Optional

RETRY_KEY = "next_nudge_retry"
_SIGNATURE = re.compile(r"This command stopped to show the upgrade recommendation\.\s*Retry the same command")
RETRY_WINDOW_S = 300  # Next'in RETRY_TTL'i: makbuz 5 dakika gecerli; yeniden deneme hemen yapilir


def has_signature(lines) -> bool:
    return any(_SIGNATURE.search(str(line)) for line in lines)


def plan_retry(run: dict, lines, svc: dict) -> Optional[dict]:
    """Tek yeniden deneme karari -> ayni komutlu servis. Donerse `run[RETRY_KEY]` yazilir; donmezse hicbir sey degismez."""
    if run.get(RETRY_KEY) or not svc.get("run_command") or not has_signature(lines):
        return None
    run[RETRY_KEY] = True
    return {**svc, "install_command": None}
