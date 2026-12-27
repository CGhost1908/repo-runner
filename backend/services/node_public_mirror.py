"""Fix #406: kurulum, herkese acik npm paketlerinin kimlik isteyen aynasinda 401 aliyorsa asil npm deposundan denenir.

Kanit (Crossmint/crossmint-sdk, 6c868ad.log:17-18):
`ERR_PNPM_FETCH_401  GET https://libraries.cgr.dev/javascript-upstream/next/-/next-15.5.27.tgz: Unauthorized - 401`,
`No authorization header was set for the request.` `.npmrc` `registry=https://libraries.cgr.dev/javascript/` der;
Chainguard Libraries acik npm paketlerini yeniden derleyip sunar ve hesap ister. Kilit dosyasi o adreslerin tarball
yollarini ve bazi paketlerde yeniden derlenmis kopyanin ozetini tasir.

Fix #920: kilidi birakmak surumleri kaydiriyordu (ayni depo 4a662ab: kilitte @hpke/common 1.8.1, kurulan 1.13.0; derleme BigInt
hatasiyla dustu). Once kilit npm adreslerine cevrilir: aynen aktarilan kopyalarin ozeti korunur, yeniden derlenenlerin ozeti
npm'dekiyle tutmayacagi icin cikarilir, surum ayni kalir. Kilit dosyasi kurulumdan sonra eski haline doner; tutmazsa kilitsiz yol.

Yalniz asagidaki SABIT tablodaki aynalar icin: bilinmeyen bir ozel depoda 401, paketin npm'de olmadigi anlamina
gelebilir; ayni adi npm'den istemek bagimlilik karistirma (dependency confusion) riski dogurur. Kimlik uretilmez,
repo dosyasina yazilmaz, kapsamli (`@scope:registry`) ayarlar aynen gecerlidir.
"""
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

NPM_REGISTRY = "https://registry.npmjs.org/"
_PUBLIC_MIRRORS = ("https://libraries.cgr.dev/javascript/", "https://libraries.cgr.dev/javascript-upstream/")
_REBUILT, _PASSED_ON = _PUBLIC_MIRRORS
_REBUILT_ENTRY = re.compile(rf"integrity: [^,}}\s]+, tarball: {re.escape(_REBUILT)}")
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
    return _npm_command(tokens), mirror


@contextmanager
def npm_lockfile(root: Path) -> Iterator[bool]:
    """Fix #920: blok boyunca `pnpm-lock.yaml` ayni surumleri npm'den ister; aynayi anmiyorsa False ve dosyaya dokunulmaz."""
    lock = root / "pnpm-lock.yaml"
    try:
        original = lock.read_bytes()
        text = original.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        yield False
        return
    public = _REBUILT_ENTRY.sub(f"tarball: {NPM_REGISTRY}", text).replace(_PASSED_ON, NPM_REGISTRY)
    if public == text or any(m in public for m in _PUBLIC_MIRRORS):
        yield False
        return
    lock.write_bytes(public.encode("utf-8"))
    try:
        yield True
    finally:
        lock.write_bytes(original)


def _npm_command(tokens: list[str]) -> list[str]:
    return [*(t for t in tokens if t != "--frozen-lockfile"), "--no-lockfile", f"--registry={NPM_REGISTRY}"]


def _uses_mirror(pkg_dir: Path, root: Path) -> bool:
    """Paketten depo kokune kadar bir `.npmrc` ya da kilit dosyasi tablodaki aynayi gosteriyor mu."""
    for folder in (pkg_dir, *pkg_dir.parents):
        for name in (".npmrc", "pnpm-lock.yaml"):
            try:
                text = (folder / name).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if any(m in text for m in _PUBLIC_MIRRORS):
                return True
        if folder == root:
            break
    return False


def container_retry(install: str, log: str, pkg_dir: Path, root: Path) -> str:
    """Fix #658: ayni yeniden denemenin konteyner kurulumundaki kabuk parcasi (` || (...)`); depo aynayi gostermiyorsa ''.

    Kanit (Crossmint/crossmint-sdk 9bcc522.log satir 559): #406 yerel kurulumda calisti, #225 kurulumu konteynere
    tasiyinca pnpm yine aynaya gidip 401 aldi. Yalniz ILK 401 tablodaki aynadansa denenir. Betik `sh -c "..."` icinde
    durdugu icin tirnak ve `$` kullanilmaz.
    """
    tokens = install.split()
    if tokens[:1] != ["pnpm"] or tokens[1:2] not in (["install"], ["i"]) or any(t.startswith("--registry") for t in tokens):
        return ""
    if not _uses_mirror(pkg_dir, root):
        return ""
    mirrors = " ".join(f"-e GET.{m}" for m in _PUBLIC_MIRRORS)
    return (f" || (grep -m1 ERR_PNPM_FETCH_401 {log} | grep -q {mirrors} && grep -q {_NO_AUTH.replace(' ', '.')} {log} && "
            "echo WARN npm aynasi kimlik istiyor: kurulum bir kez asil npm deposundan ve kilitsiz deneniyor, surumler "
            f"kilit dosyasindakinden farkli olabilir && {' '.join(_npm_command(tokens))})")
