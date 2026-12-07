"""Host ve Origin denetimi (Fix #45): DNS rebinding ve capraz-site istekleri engeller.

API kimliksiz komut calistirir; yalniz 127.0.0.1'e baglanmak yetmez:
- DNS rebinding'de tarayici saldirgan adini 127.0.0.1'e cozer, istek `Host: evil.example` ile gelir -> Host denetimi.
- Capraz-site form/fetch POST'u (CORS-basit istek) yanit okunmasa da yan etki yaratir -> Origin/Sec-Fetch-Site denetimi.

Mesru istemciler (hepsi ayni kokenden, goreli `/api/...` cagirir):
- backend'in sundugu SPA ve Tauri release penceresi: Host 127.0.0.1:7001, Origin http://127.0.0.1:7001
- Vite dev (7000, changeOrigin proxy): Host 127.0.0.1:7001, Origin http://localhost:7000
- Tauri kendi koken(ler)i (pencere backend'e gecmeden once): tauri://localhost, http(s)://tauri.localhost
- curl / tools/repo_trial.py: Origin yok.
"""
import json
import os
from urllib.parse import urlsplit

DEFAULT_HOSTS = frozenset({"localhost", "127.0.0.1", "[::1]"})
TAURI_ORIGINS = frozenset({"tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"})
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
HOST_MSG = "Erişim reddedildi: izin verilmeyen Host başlığı."
ORIGIN_MSG = "Erişim reddedildi: izin verilmeyen köken (Origin)."


def allowed_hosts() -> set[str]:
    """Varsayilan yerel adlar + REPO_RUNNER_ALLOWED_HOSTS (virgulle ayrilmis). Her istekte okunur."""
    extra = os.environ.get("REPO_RUNNER_ALLOWED_HOSTS", "")
    return set(DEFAULT_HOSTS) | {h.strip().lower() for h in extra.split(",") if h.strip()}


def _host_name(host: str) -> str:
    host = host.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        return host[: end + 1] if end != -1 else host
    return host.rsplit(":", 1)[0] if ":" in host else host


def is_allowed_host(host: str | None) -> bool:
    if not host:
        return False
    return _host_name(host) in allowed_hosts()


def is_allowed_origin(origin: str) -> bool:
    origin = origin.strip().lower().rstrip("/")
    if origin in TAURI_ORIGINS:
        return True
    try:
        parts = urlsplit(origin)
        parts.port  # gecersiz port -> ValueError
    except ValueError:
        return False
    if parts.path or parts.query or parts.fragment or "@" in parts.netloc:
        return False
    if parts.scheme in ("http", "https") and parts.hostname in ("localhost", "127.0.0.1"):
        return True
    return parts.scheme == "http" and parts.hostname == "::1"


def _header(scope, name: bytes) -> str | None:
    for k, v in scope.get("headers") or []:
        if k.lower() == name:
            return v.decode("latin-1")
    return None


class LocalOnlyMiddleware:
    """Saf ASGI: http ve websocket kapsamlarinda Host, durum degistiren HTTP yontemlerinde Origin denetler."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        reason = None
        if not is_allowed_host(_header(scope, b"host")):
            reason = HOST_MSG
        elif scope["type"] == "http" and scope.get("method", "").upper() in UNSAFE_METHODS:
            origin = _header(scope, b"origin")
            if origin is not None and not is_allowed_origin(origin):
                reason = ORIGIN_MSG
            elif (_header(scope, b"sec-fetch-site") or "").strip().lower() == "cross-site":
                reason = ORIGIN_MSG
        if reason is None:
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        body = json.dumps({"detail": reason}, ensure_ascii=False).encode("utf-8")
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-type", b"application/json; charset=utf-8"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
