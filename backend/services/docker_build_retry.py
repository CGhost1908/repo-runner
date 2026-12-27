"""Fix #913: `docker build` gecici ag kesintisiyle dustuyse ayni komut bir kez yinelenir; biten katmanlar onbellekte kalir.

Kanit (paypal-examples/v6-web-sdk-sample-integration 9b083c7): 22 adimin 8.'sinde `npm error code EIDLETIMEOUT`, 1199,8 sn'lik kosu
dustu. Yalniz dusen adimin BuildKit ozetine bakilir: onceki adimlarin uyarilari sayilmaz. Adres bulunamadi, yetki, kota ve
`not found` gecici degildir.
"""
import re
from typing import Iterable, Optional

_CUT = re.compile(r"\b(?:ESOCKETTIMEDOUT|ETIMEDOUT|ECONNRESET|ERR_SOCKET_TIMEOUT|EIDLETIMEOUT)\b"
                  r"|connection reset by peer|connection was reset|TLS handshake timeout|i/o timeout|context deadline exceeded"
                  r"|Read timed out|Connection timed out|Operation timed out|spurious network error"
                  r"|curl: \((?:18|28|35|56|92)\)", re.IGNORECASE)
_WARNING = re.compile(r"\bwarn(?:ing)?\b", re.IGNORECASE)
_RULE = re.compile(r"^-{6,}$")
_TAIL = 30


def _failed_step(lines: list[str]) -> list[str]:
    """BuildKit'in iki `------` arasindaki ozeti ve sonrasi; yoksa (ornegin imaj cekilemedi) son satirlar."""
    tail = lines[-120:]
    rules = [i for i, line in enumerate(tail) if _RULE.match(line.strip())]
    return tail[rules[0]:] if len(rules) >= 2 else lines[-_TAIL:]


def network_cut(lines: Iterable[str]) -> Optional[str]:
    """Dusen adimdaki kesinti satiri ya da None."""
    for line in _failed_step([str(x) for x in lines]):
        if _CUT.search(line) and not _WARNING.search(line):
            return line.strip()[:200]
    return None
