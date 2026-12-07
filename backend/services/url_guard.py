"""/open-browser icin saf URL dogrulama: yalnizca yerel http(s) adresleri acilabilir (Fix #43)."""
from urllib.parse import urlsplit, urlunsplit

MAX_URL_LEN = 2048
ALLOWED_SCHEMES = frozenset({"http", "https"})
ALLOWED_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})


def _has_bad_chars(url: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in url)


def is_allowed_browser_url(url: str) -> bool:
    if not isinstance(url, str) or not url or len(url) > MAX_URL_LEN or _has_bad_chars(url):
        return False
    try:
        parts = urlsplit(url)
        host = parts.hostname
        parts.port  # gecersiz port ValueError firlatir
    except ValueError:
        return False
    if parts.scheme.lower() not in ALLOWED_SCHEMES:
        return False
    if "@" in parts.netloc or not host:
        return False
    return host.lower() in ALLOWED_HOSTS


def normalize_browser_url(url: str) -> str:
    """Dogrulanmis URL'yi acilacak bicime getirir: 0.0.0.0 -> 127.0.0.1."""
    parts = urlsplit(url)
    if (parts.hostname or "") == "0.0.0.0":
        netloc = "127.0.0.1" + (f":{parts.port}" if parts.port is not None else "")
        parts = parts._replace(netloc=netloc)
        return urlunsplit(parts)
    return url
