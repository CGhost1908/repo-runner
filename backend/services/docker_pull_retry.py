"""Fix #409: Docker imaj indirmesi gecici ag hatasiyla kesildiyse ayni komut bir kez yeniden denenir.

Kanit (shipkeepdev/shipkeep, 380951c.log:302): `pnpm dev` once `docker compose ... up -d --wait` calistirir; 12 imajdan
sonuncusunda `failed to copy: httpReadSeeker: failed open: failed to do request: Get
"https://production.cloudfront.docker.com/...": context deadline exceeded`, ardindan cikis 1. Inen katmanlar Docker'da
kalir, yani ikinci deneme yalniz eksigi indirir. Kimlik, kota (`toomanyrequests`) ve `not found` gecici degildir.
"""
import re
from typing import Optional

RETRY_KEY = "docker_pull_retry"
TAIL_LINES = 40
_PULL = re.compile(r"failed to copy: httpReadSeeker|failed to do request: (?:Get|Head) \"https://[\w.-]*docker\.(?:com|io)/"
                   r"|failed to resolve reference \"")
_TRANSIENT = re.compile(r"context deadline exceeded|TLS handshake timeout|i/o timeout|connection reset by peer|unexpected EOF"
                        r"|Client\.Timeout exceeded|forcibly closed by the remote host")
_PERMANENT = re.compile(r"toomanyrequests|\b40[134]\b|unauthorized|not found|denied", re.IGNORECASE)


def has_signature(lines) -> bool:
    tail = [str(x) for x in list(lines)[-TAIL_LINES:]]
    # imzali URL (Signature=...) rastgele metin tasir; kalici hata sozcukleri yalniz URL disinda aranir
    return any(_PULL.search(x) and _TRANSIENT.search(x) and not _PERMANENT.search(re.sub(r"https?://\S+", "", x)) for x in tail)


def plan_retry(run: dict, lines, svc: dict) -> Optional[dict]:
    """Ayni komutlu servis ya da None; donerse `run[RETRY_KEY]` yazilir (kosu basina bir kez)."""
    if run.get(RETRY_KEY) or not svc.get("run_command") or not has_signature(lines):
        return None
    run[RETRY_KEY] = True
    return {**svc, "install_command": None}
