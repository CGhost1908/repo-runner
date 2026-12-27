"""Fix #743: node kurulumu yalniz gecici ag kesintisiyle dustuyse ayni komut bir kez yeniden denenir.

Kanit (bitmakerla/estela 751ecea.log): dort `There appears to be trouble with your network connection. Retrying...` satirindan
sonra `date-fns-2.29.3.tgz: ESOCKETTIMEDOUT`; ayni depo bir onceki denemede kurulmustu. yarn v1 tek istege 30 sn tanir, bu
yuzden yarn'da sure de uzatilir. Inen paketler onbellekte kalir. Adres bulunamadi (ENOTFOUND) ya da yetki hatasi gecici sayilmaz.
"""
import re
from typing import Optional

YARN_TIMEOUT = "--network-timeout"
YARN_TIMEOUT_MS = "300000"
_CUT = re.compile(r"\b(?:ESOCKETTIMEDOUT|ETIMEDOUT|ECONNRESET|ERR_SOCKET_TIMEOUT|EIDLETIMEOUT)\b")  # EIDLETIMEOUT: Fix #913
_FATAL = re.compile(r"^\s*(?:error\b|npm (?:error|ERR!)|\[?ERR_PNPM_|ERR_PNPM_)", re.IGNORECASE)


def retry_tokens(tokens: list[str], output: str) -> Optional[list[str]]:
    """Son hata satiri ag kesintisiyse yeniden deneme komutu, degilse None. Uyari satirlari sayilmaz."""
    if not any(_FATAL.match(line) and _CUT.search(line) for line in output.splitlines()):
        return None
    if tokens[0].lower().removesuffix(".cmd") == "yarn" and YARN_TIMEOUT not in tokens and "ESOCKETTIMEDOUT" in output:
        return [*tokens, YARN_TIMEOUT, YARN_TIMEOUT_MS]  # ESOCKETTIMEDOUT yalniz yarn v1'in iletisi; berry bu bayragi tanimaz
    return list(tokens)
