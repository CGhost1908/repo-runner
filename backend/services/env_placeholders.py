"""Sablondan kopyalanan `.env`de HICBIR makinede gecerli olamayacak yer tutucu satirlar yorum satirina cevrilir.

Fix #521 (Shmakov/Honeypot, aff98ce): .env.example `HONEYPOT_SERVER__TLS_CERT=/path/to/cert.pem` diyor, bolum basligi
`# TLS (optional)`. Kopya ayni kalinca uygulama TLS acik saniyor (`Web server starting on https://0.0.0.0:443`), sertifika
dosyasi olmadigi icin web sunucusu hic dinlemiyor. Yalniz sertifika/anahtar dosyasini gosteren `path/to/` degerleri alinir:
baska bir yolu (`UPLOAD_DIR=/path/to/x`) uygulama kendisi olusturabilir.
Fix #522 (DFE-Digital/early-years-foundation-recovery): `RAILS_MASTER_KEY=xxxxxxxxxxxxxxxx` -> `key must be 16 bytes`. Rails
anahtari 32 onaltilik karakterdir; baska bir deger sifreli dosyayi acamaz ve acilisi oldurur. Anahtar yokken Rails
kimlik bilgilerini bos kabul edip acilir. Gecerli bicimli deger ve kullanicinin kendi .env dosyasi degismez.
"""
import re

_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*?)\s*$")
_TLS_NAME = re.compile(r"(?:^|_)(?:TLS|SSL|CERT|CERTIFICATE)(?:_|$)", re.IGNORECASE)
_CERT_FILE = re.compile(r"\.(?:pem|crt|cer|key)$", re.IGNORECASE)
_PLACEHOLDER_PATH = re.compile(r"(?:^|/)path/to/", re.IGNORECASE)
_RAILS_KEY = re.compile(r"[0-9a-fA-F]{32}")


def _is_placeholder(name: str, raw: str) -> bool:
    value = re.split(r"\s+#", raw, maxsplit=1)[0].strip().strip("'\"")
    if name == "RAILS_MASTER_KEY":
        return bool(value) and "$" not in value and not _RAILS_KEY.fullmatch(value)
    return bool(_PLACEHOLDER_PATH.search(value) and _TLS_NAME.search(name) and _CERT_FILE.search(value))


def neutralize(text: str) -> tuple[str, list[str]]:
    """(yeni metin, yorum satirina cevrilen degisken adlari); yer tutucu yoksa metin aynen doner."""
    names: list[str] = []
    out: list[str] = []
    for line in text.splitlines(keepends=True):
        m = _LINE.match(line)
        if m and _is_placeholder(m.group(1), m.group(2)):
            names.append(m.group(1))
            line = "# " + line
        out.append(line)
    return ("".join(out), names) if names else (text, [])
