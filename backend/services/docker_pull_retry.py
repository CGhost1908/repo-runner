"""Fix #409: Docker imaj indirmesi gecici ag hatasiyla kesildiyse ayni komut bir kez yeniden denenir.

Kanit (shipkeepdev/shipkeep, 380951c.log:302): `pnpm dev` once `docker compose ... up -d --wait` calistirir; 12 imajdan
sonuncusunda `failed to copy: httpReadSeeker: failed open: failed to do request: Get
"https://production.cloudfront.docker.com/...": context deadline exceeded`, ardindan cikis 1. Inen katmanlar Docker'da
kalir, yani ikinci deneme yalniz eksigi indirir. Kimlik, kota (`toomanyrequests`) ve `not found` gecici degildir.

Fix #644: Docker istemcisi motorla baglantisini kapsayici calisirken kaybederse (`level=error msg="error waiting for
container: unexpected EOF"`, cikis 125) uygulama hata vermemistir; motor yeniden baslamistir. Ayni komut bir kez yeniden
denenir. Kanit (liberusoftware/project-real-estate-laravel-php-filament, 4dde2e7.log:1567-1568): composer indirirken
motor koptu, kayit 120 sn'de `fail`; ayni satir iloveitaly/python-starter-template d90aca7.log:1352 icinde de var. Kimlik/kota/`not found` gibi kalici
hatalar yine yeniden denenmez; imza yoksa davranis birebir ayni.

Fix #816 (cezarykluczynski/stapi 22c0bd1): inen katman Docker deposuna yazilirken kayboldu (`failed commit on ref "layer-sha256:..."
... commit failed: rename ...`); ayni anda baska bir islem imaj temizliyordu. Disk dolu ya da salt okunursa yeniden denenmez.
"""
import re
from typing import Optional

RETRY_KEY = "docker_pull_retry"
TAIL_LINES = 40
_PULL = re.compile(r"failed to copy: httpReadSeeker|failed to do request: (?:Get|Head) \"https://[\w.-]*docker\.(?:com|io)/"
                   r"|failed to resolve reference \"")
_TRANSIENT = re.compile(r"context deadline exceeded|TLS handshake timeout|i/o timeout|connection reset by peer|unexpected EOF"
                        r"|Client\.Timeout exceeded|forcibly closed by the remote host")
_ENGINE_LOST = re.compile(r"error waiting for container: unexpected EOF"
                          # Fix #614: motor yeniden acilirken yan servis pod'u da kaybolur (manyfold3d/manyfold 4dde2e7.log:967)
                          r"|joining network namespace of container: No such container: rr_pod_")
_LOST_LAYER = re.compile(r"failed commit on ref \"(?:layer|config|manifest|index)-sha256:[0-9a-f]{64}\": commit failed: rename "
                         r"|content digest sha256:[0-9a-f]{64}: not found")
_DISK = re.compile(r"no space left|read-only file system|input/output error", re.IGNORECASE)
_PERMANENT = re.compile(r"toomanyrequests|\b40[134]\b|unauthorized|not found|denied", re.IGNORECASE)


def has_signature(lines) -> bool:
    tail = [str(x) for x in list(lines)[-TAIL_LINES:]]
    # imzali URL (Signature=...) rastgele metin tasir; kalici hata sozcukleri yalniz URL disinda aranir
    return any((_PULL.search(x) and _TRANSIENT.search(x) and not _PERMANENT.search(re.sub(r"https?://\S+", "", x)))
               or _ENGINE_LOST.search(x) or (_LOST_LAYER.search(x) and not _DISK.search(x)) for x in tail)


def plan_retry(run: dict, lines, svc: dict) -> Optional[dict]:
    """Ayni komutlu servis ya da None; donerse `run[RETRY_KEY]` yazilir (kosu basina bir kez)."""
    if run.get(RETRY_KEY) or not svc.get("run_command") or not has_signature(lines):
        return None
    run[RETRY_KEY] = True
    return {**svc, "install_command": None}
