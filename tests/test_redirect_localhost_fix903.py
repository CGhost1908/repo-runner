"""Fix #903: 127.0.0.1 icin disari yonlendiren uygulama, kullanicinin acacagi localhost adresinden de sorulur (lylo/pagecord)."""
import httpx

from backend.services import root_verdict


def _get(localhost):
    def get(url, **_):
        if not url.startswith("http://"):
            raise httpx.ConnectError("no tls")
        if "127.0.0.1" in url:
            return httpx.Response(302, headers={"location": "http://localhost:3000/"})
        return localhost
    return get


def test_localhost_answer_is_the_verdict(monkeypatch):
    monkeypatch.setattr(root_verdict.httpx, "get", _get(httpx.Response(200)))
    assert root_verdict.redirect_check(8308, 302, {8308}) == (None, "[HEALTH] redirect 302 -> / -> 200")


def test_leaving_from_both_addresses_is_still_reported(monkeypatch):
    monkeypatch.setattr(root_verdict.httpx, "get", _get(httpx.Response(302, headers={"location": "http://localhost:3000/"})))
    code, line = root_verdict.redirect_check(8308, 302, {8308})
    assert code is None and "http://localhost:3000/" in line and "sorulmadı" in line
