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


# Fix #791 (safe-global/safe-client-gateway 658a627): `redis-stack` indirmesi saniyeler icinde dustu, etiket Docker Hub'da duruyor.
# Gunluk hatanin ilk 200 karakterini (katman satirlarini) yazdigi icin asil neden kayboldu; hata metni en sondadir.
_LASTING = re.compile(r"manifest unknown|not found|no matching manifest|denied|toomanyrequests|unauthorized|no space left|"
                      r"read-only file system|invalid reference", re.IGNORECASE)
# Fix #814 (mateaix/mateclaw 38e81f0): `NotFound: content digest sha256:...: not found` etiketin yoklugu degil, inen katmanin Docker
# deposundan kaybolmasidir; ayni `postgres:16` dakikalar sonra indi. Kalici sayildigi icin uygulama 1777 sn sonra veritabanisiz dustu.
_LOST_CONTENT = re.compile(r"content digest sha256:[0-9a-f]{64}: not found", re.IGNORECASE)
_NOISE = re.compile(r"^(?:[0-9a-f]{6,64}: |[\w.-]+: Pulling from |Unable to find image |Run 'docker |Digest: |Status: |\s*$)")


def interrupted_pull(error: str) -> bool:
    """Imaj yerelde yoktu ve indirme gecici bir nedenle dustu (olmayan etiket, yetki, kota ve disk haric)."""
    rest = _LOST_CONTENT.sub("", error or "")
    return ("Unable to find image" in rest or rest != (error or "")) and not _LASTING.search(rest)


def reason(error: str) -> str:
    """docker ciktisindan, indirme ilerlemesi atilmis asil hata."""
    lines = [line.strip() for line in (error or "").splitlines() if not _NOISE.match(line)]
    return (" ".join(lines) or (error or "").strip())[-300:]


def official_image(image: str, error: str) -> Optional[str]:
    """Indirilemeyen ayna imajinin Docker Hub'daki resmi adi; ayna degilse ya da hata indirmeyle ilgili degilse None."""
    if image.startswith(_HUB) or not _PULL_FAILED.search(error or ""):
        return None
    m = _MIRRORED.fullmatch(image)
    return m.group(1) if m else None
