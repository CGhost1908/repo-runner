"""Fix #255: Ruby `ffi` gem'i sistem kutuphanesini bulamadi (`Could not open library 'libX.so'`) -> konteynerde apt + tek yeniden deneme.

Yalniz KONTEYNER yolu (docker run ... ruby:<surum> sh -c "..."): ana makineye hicbir sey kurulmaz. Kutuphane adi ACIK bir tablo
ile Debian paketine cevrilir; tabloda olmayan ad icin davranis degismez (yeniden deneme yok). Tabloya yalniz gercek Debian
(bookworm/trixie) paket adlari girer; her giris `lib<ad>.so` -> o kutuphanenin gelistirme paketi (.so baglantisini saglar).
Ust sinir 1 yeniden deneme (`run[RETRY_KEY]`); uyari/hata satirlari gizlenmez, apt hatasi yalniz uyari yazar.
"""
import re
from typing import Optional

RETRY_KEY = "ruby_ffi_retry"
MAX_PACKAGES = 3

# kutuphane taban adi (lib on eki ve .so soneki atilmis) -> Debian paketi (packages.debian.org'da bulunan adlar)
LIB_TO_DEBIAN = {
    "assimp": "libassimp-dev",
    "vips": "libvips-dev",
    "magic": "libmagic-dev",
    "gmp": "libgmp-dev",
    "yaml": "libyaml-dev",
    "sodium": "libsodium-dev",
    "zbar": "libzbar-dev",
    "sqlite3": "libsqlite3-dev",
    "pq": "libpq-dev",
    "cairo": "libcairo2-dev",
    "ffi": "libffi-dev",
}
_LIB_RE = re.compile(r"Could not open library '(lib[A-Za-z0-9_+.-]*?)\.so(?:\.\d+)*'")
_IMAGE_RE = re.compile(r"\bruby:(\S+)")
_SH_C = ' sh -c "'


def libs_from_log(lines) -> list[str]:
    """Gunlukte `Could not open library 'libX.so'` ile gecen taban adlar (sirali, tekrarsiz; 'lib' on eki atilmis)."""
    out: list[str] = []
    for line in lines:
        for m in _LIB_RE.finditer(str(line)):
            base = m.group(1)[3:]
            if base and base not in out:
                out.append(base)
    return out


def packages_for(lines) -> list[str]:
    """Tabloda bulunan kutuphanelerin Debian paketleri (en cok MAX_PACKAGES); tabloda olmayan ad atlanir."""
    return sorted({LIB_TO_DEBIAN[b] for b in libs_from_log(lines) if b in LIB_TO_DEBIAN})[:MAX_PACKAGES]


def apt_group(packages: list[str]) -> str:
    """Cift tirnaksiz kabuk parcasi (`sh -c "..."` icine konur); hata uyari yazar, calisma surer."""
    return ("(apt-get update && apt-get install -y --no-install-recommends " + " ".join(packages)
            + " || echo 'UYARI: apt ile ffi kutuphanesi kurulamadi')")


def plan_retry(run: dict, lines, svc: dict) -> Optional[tuple[dict, list[str]]]:
    """Tek yeniden deneme karari -> (yeni servis, kurulan paketler). Donerse `run[RETRY_KEY]` yazilir; donmezse hicbir sey degismez."""
    cmd = svc.get("run_command") or ""
    if run.get(RETRY_KEY) or not cmd.startswith("docker run ") or _SH_C not in cmd:
        return None
    image = _IMAGE_RE.search(cmd)
    if not image or "alpine" in image.group(1):   # apt yalniz Debian tabanli ruby imajinda
        return None
    pkgs = packages_for(lines)
    if not pkgs or all(p in cmd for p in pkgs):
        return None
    head, tail = cmd.split(_SH_C, 1)
    run[RETRY_KEY] = pkgs
    return {**svc, "run_command": f'{head}{_SH_C}{apt_group(pkgs)}; {tail}'}, pkgs
