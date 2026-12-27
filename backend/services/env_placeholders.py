"""Sablondan kopyalanan `.env`de HICBIR makinede gecerli olamayacak yer tutucu satirlar yorum satirina cevrilir.

Fix #521 (Shmakov/Honeypot, aff98ce): .env.example `HONEYPOT_SERVER__TLS_CERT=/path/to/cert.pem` diyor, bolum basligi
`# TLS (optional)`. Kopya ayni kalinca uygulama TLS acik saniyor (`Web server starting on https://0.0.0.0:443`), sertifika
dosyasi olmadigi icin web sunucusu hic dinlemiyor. Yalniz sertifika/anahtar dosyasini gosteren `path/to/` degerleri alinir:
baska bir yolu (`UPLOAD_DIR=/path/to/x`) uygulama kendisi olusturabilir.
Fix #522 (DFE-Digital/early-years-foundation-recovery): `RAILS_MASTER_KEY=xxxxxxxxxxxxxxxx` -> `key must be 16 bytes`. Rails
anahtari 32 onaltilik karakterdir; baska bir deger sifreli dosyayi acamaz ve acilisi oldurur. Anahtar yokken Rails
kimlik bilgilerini bos kabul edip acilir. Gecerli bicimli deger ve kullanicinin kendi .env dosyasi degismez.
Fix #686 (sbaerlocher/savvy 751ecea): OAUTH_CLIENT_ID ve OAUTH_CLIENT_SECRET bos, OAUTH_ISSUER=https://auth.example.com/...
-> `OAUTH_CLIENT_ID must be set when OAuth is partially configured`. Kimligi bos bir giris grubunda RFC 2606 adresi hicbir
sunucuyu gostermez; yalniz o adres bosaltilir. Kimligi (kismen de olsa) dolu grup degismez. SMTP/MAIL bilerek disarida:
kullanici adi olmayan posta sunucusu gecerli bir ayardir (reviactyl/panel: MAIL_HOST=smtp.example.com).
"""
import re
from typing import Mapping

_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*?)\s*$")
_TLS_NAME = re.compile(r"(?:^|_)(?:TLS|SSL|CERT|CERTIFICATE)(?:_|$)", re.IGNORECASE)
_CERT_FILE = re.compile(r"\.(?:pem|crt|cer|key)$", re.IGNORECASE)
_PLACEHOLDER_PATH = re.compile(r"(?:^|/)path/to/", re.IGNORECASE)
_RAILS_KEY = re.compile(r"[0-9a-fA-F]{32}")

_LOGIN_GROUP = re.compile(r"^(?:\w*?_)?(?:OAUTH2?|OIDC|SSO|SAML2?|KEYCLOAK|AUTH0|OKTA|AUTHENTIK|AUTHELIA)_", re.IGNORECASE)
_IDENTITY = re.compile(r"(?:CLIENT_?ID|CLIENT_?SECRET|APP_?ID|APP_?SECRET)$", re.IGNORECASE)
_RESERVED_ADDRESS = re.compile(  # RFC 2606: example.com/.net/.org ve .example
    r"(?:https?://)?(?:[\w-]+\.)*(?:example\.(?:com|net|org)|[\w-]+\.example)(?::\d+)?(?:[/?#]\S*)?", re.IGNORECASE)


def _value(raw: str) -> str:
    return re.split(r"(?:^|\s+)#", raw, maxsplit=1)[0].strip().strip("'\"")


def unusable_login_addresses(values: Mapping[str, str]) -> set[str]:
    """Fix #686: kimlik anahtarlari var ama hepsi bos olan giris gruplarindaki yer tutucu adreslerin adlari."""
    groups: dict[str, dict[str, str]] = {}
    for key, raw in values.items():
        if m := _LOGIN_GROUP.match(key):
            groups.setdefault(m.group(0).upper(), {})[key] = _value(raw)
    out: set[str] = set()
    for group in groups.values():
        identity = [v for k, v in group.items() if _IDENTITY.search(k)]
        if identity and not any(identity):
            out |= {k for k, v in group.items() if _RESERVED_ADDRESS.fullmatch(v)}
    return out


def _is_placeholder(name: str, raw: str) -> bool:
    value = _value(raw)
    if name == "RAILS_MASTER_KEY":
        return bool(value) and "$" not in value and not _RAILS_KEY.fullmatch(value)
    return bool(_PLACEHOLDER_PATH.search(value) and _TLS_NAME.search(name) and _CERT_FILE.search(value))


def neutralize(text: str, given: Mapping[str, str] = {}) -> tuple[str, list[str]]:
    """(yeni metin, kullanilmayan degisken adlari); yer tutucu yoksa metin aynen doner. `given`: kullanicinin degerleri."""
    declared = {m.group(1): m.group(2) for m in map(_LINE.match, text.splitlines()) if m}
    emptied = unusable_login_addresses({**declared, **given}) - set(given)
    names: list[str] = []
    out: list[str] = []
    for line in text.splitlines(keepends=True):
        m = _LINE.match(line)
        if m and _is_placeholder(m.group(1), m.group(2)):
            names.append(m.group(1))
            line = "# " + line
        elif m and m.group(1) in emptied:
            names.append(m.group(1))
            line = line[:m.start(2)].rstrip() + line[len(line.rstrip("\r\n")):]
        out.append(line)
    return ("".join(out), names) if names else (text, [])
