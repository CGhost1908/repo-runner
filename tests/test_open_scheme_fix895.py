"""Fix #895: yalniz TLS konusan sunucunun adresi `https://` ile verilir ve olculur (snowmerak/dbsc-go, davefx/clipboardwire)."""
import httpx
import pytest

from backend.services import root_verdict
from tools.trials import loop


def _server(http, https):
    def get(url, **_):
        answer = https if url.startswith("https") else http
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer)
    return get


@pytest.mark.parametrize("http, https, scheme", [
    (400, 200, "https"), (httpx.RemoteProtocolError("reset"), 404, "https"), (200, httpx.ConnectError("no tls"), "http"),
    (404, 200, "http"), (400, httpx.ConnectError("no tls"), "http"), (httpx.ReadTimeout("slow"), 200, "http")])
def test_scheme_shown_to_the_user(monkeypatch, http, https, scheme):
    monkeypatch.setattr(root_verdict.httpx, "get", _server(http, https))
    assert root_verdict.local_scheme(8301) == scheme


def test_root_is_measured_over_tls(monkeypatch):
    monkeypatch.setattr(loop.httpx, "get", _server(400, 200))
    assert loop.root_statuses({"port": 8301}, 8301) == {"8301": 200}
    monkeypatch.setattr(loop.httpx, "get", _server(400, httpx.ConnectError("no tls")))
    assert loop.root_statuses({"port": 8301}, 8301) == {"8301": 400}
