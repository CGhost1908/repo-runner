"""Fix #645: compose'un andigi Docker Hub aynasi yanit vermezse yan servisin resmi imaji Docker Hub'dan alinir.

Kanit (myccarl/ai-shortVideo-pipeline 85bdd52): `docker.m.daocloud.io/library/postgres:16-alpine ... failed to resolve
reference`; ayni imaj 606dd25'te aynadan inmisti. `library/` Docker Hub'in resmi imaj ad alanidir.
Yalniz bilinen resmi veritabani/onbellek imajlari (kurumsal kayitlarda da `library/` projesi olabilir) ve yalniz imaj
indirilemediginde. Etiket ayni kalir; ozet (`@sha256:`) ile sabitlenmis imaj da ayni ozetle istenir.
"""
import re
from typing import Optional

_OFFICIAL = "postgres|mysql|mariadb|redis|valkey|mongo|memcached|rabbitmq|elasticsearch|influxdb|cassandra|couchdb|neo4j"
_MIRRORED = re.compile(rf"[\w-]+(?:\.[\w-]+)+(?::\d+)?/(?:[\w.-]+/)*library/((?:{_OFFICIAL})(?::[\w.-]+)?(?:@sha256:[0-9a-f]{{64}})?)")
_HUB = ("docker.io/", "index.docker.io/", "registry-1.docker.io/")
_PULL_FAILED = re.compile(r"failed to resolve reference|unable to find image|error pinging|manifest unknown|no such manifest|"
                          r"TLS handshake timeout|timed out after|pull access denied", re.IGNORECASE)


def official_image(image: str, error: str) -> Optional[str]:
    """Indirilemeyen ayna imajinin Docker Hub'daki resmi adi; ayna degilse ya da hata indirmeyle ilgili degilse None."""
    if image.startswith(_HUB) or not _PULL_FAILED.search(error or ""):
        return None
    m = _MIRRORED.fullmatch(image)
    return m.group(1) if m else None
