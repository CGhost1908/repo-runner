"""Fix #406: kurulum, herkese acik npm paketlerinin kimlik isteyen aynasinda 401 aliyorsa asil npm deposundan denenir.

Kanit (Crossmint/crossmint-sdk, 6c868ad.log:17-18):
`ERR_PNPM_FETCH_401  GET https://libraries.cgr.dev/javascript-upstream/next/-/next-15.5.27.tgz: Unauthorized - 401`,
`No authorization header was set for the request.` `.npmrc` `registry=https://libraries.cgr.dev/javascript/` der;
Chainguard Libraries acik npm paketlerini yeniden derleyip sunar ve hesap ister. Kilit dosyasi o adreslerin tarball
yollarini ve bazi paketlerde yeniden derlenmis kopyanin ozetini tasidigi icin yeniden deneme kilitsiz yapilir.

Yalniz asagidaki SABIT tablodaki aynalar icin: bilinmeyen bir ozel depoda 401, paketin npm'de olmadigi anlamina
gelebilir; ayni adi npm'den istemek bagimlilik karistirma (dependency confusion) riski dogurur. Kimlik uretilmez,
repo dosyasina yazilmaz, kapsamli (`@scope:registry`) ayarlar aynen gecerlidir.
"""
import re
from typing import Optional

NPM_REGISTRY = "https://registry.npmjs.org/"
_PUBLIC_MIRRORS = ("https://libraries.cgr.dev/javascript/", "https://libraries.cgr.dev/javascript-upstream/")
_FETCH_401 = re.compile(r"ERR_PNPM_FETCH_401\s+GET\s+(https://\S+?):?\s")
_NO_AUTH = "No authorization header was set for the request"


def public_mirror_retry(tokens: list[str], output: str) -> Optional[tuple[list[str], str]]:
    """(yeniden deneme komutu, ayna adresi); imza tam degilse None. Yalniz sade pnpm kurulumu."""
    if not tokens or tokens[0].lower().removesuffix(".cmd") != "pnpm" or tokens[1:2] not in (["install"], ["i"]):
        return None
    if _NO_AUTH not in output or any(t.startswith("--registry") for t in tokens):
        return None
    urls = _FETCH_401.findall(output)
    mirror = next((m for m in _PUBLIC_MIRRORS if urls and urls[0].startswith(m)), None)
    if mirror is None:
        return None
    kept = [t for t in tokens if t != "--frozen-lockfile"]
    return [*kept, "--no-lockfile", f"--registry={NPM_REGISTRY}"], mirror
