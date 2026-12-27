"""Fix #839: sunucu HTTP 5xx donuyorsa hata sayfasinin soyledigi neden gunluge yazilir.

Kanit (capell-app/capell 2667a2c): Laravel hatayi kapsayici icindeki `storage/logs/laravel.log`a yazdi, kapsayici silinince neden
kayboldu; gunlukte yalniz "HTTP 500" kaldi. Gelistirme kipindeki cercevelerin hata sayfasi nedeni basliginda tasir.
Yalniz tek satir ve en cok MAX_CHARS karakter alinir: sayfanin govdesi (ortam degiskenleri, istek basliklari) yazilmaz; adresteki
parola ve gizli deger bicimleri maskelenir. Karar degistirmez, yalniz gosterir.
"""
import html
import json
import re

MAX_CHARS = 300
MAX_BODY = 400_000
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_HEADING = re.compile(r"<h[12][^>]*>(.*?)</h[12]>", re.IGNORECASE | re.DOTALL)
_TAG = re.compile(r"<[^>]+>")
_URL_PASSWORD = re.compile(r"(\w+://[^:/\s@]*:)[^@\s]+@")
_SECRET = re.compile(r"((?:password|passwd|secret|token|api[_-]?key)\w*[\"']?\s*[=:]\s*[\"']?)[^\s\"',;)]+", re.IGNORECASE)
_EMPTY = {"", "error", "server error", "internal server error", "500 internal server error", "500", "laravel"}


def _line(text: str) -> str:
    plain = " ".join(html.unescape(_TAG.sub(" ", text)).split())
    return _SECRET.sub(r"\1***", _URL_PASSWORD.sub(r"\1***@", plain))[:MAX_CHARS]


def _json_message(body: str) -> str:
    try:
        data = json.loads(body)
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    error = data.get("error")
    source = error if isinstance(error, dict) else data
    value = next((source[k] for k in ("message", "detail", "error", "title") if isinstance(source.get(k), str)), "")
    return _line(value)


def reason(content_type: str, body: str) -> str:
    """Hata sayfasinin tek satirlik nedeni; soylemiyorsa ''."""
    text = (body or "")[:MAX_BODY]
    if "json" in (content_type or "").lower():
        found = [_json_message(text)]
    elif "<" in text[:2000]:
        found = [_line(m.group(1)) for p in (_TITLE, _HEADING) for m in p.finditer(text)]
    else:
        found = [_line(next((x for x in text.splitlines() if x.strip()), ""))]
    said = [x for x in dict.fromkeys(found) if x.lower() not in _EMPTY]
    return " | ".join(said[:2])[:MAX_CHARS]


def log_line(status: int, text: str) -> str:
    return f"[HINT] HTTP {status} sayfasının söylediği: {text} / The error page says so (Fix #839)."
