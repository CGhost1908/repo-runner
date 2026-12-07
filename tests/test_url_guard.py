"""Fix #43: /open-browser URL korumasi (saf fonksiyon; ag/surec yok)."""
import pytest

from backend.services.url_guard import is_allowed_browser_url, normalize_browser_url


@pytest.mark.parametrize("url", [
    "http://localhost:5173",
    "http://127.0.0.1:8000/x",
    "http://[::1]:3000",
    "https://localhost/",
    "http://0.0.0.0:8080/app",
    "HTTP://LOCALHOST:5173",
])
def test_allowed(url):
    assert is_allowed_browser_url(url) is True


@pytest.mark.parametrize("url", [
    "file:///C:/Windows/System32/calc.exe",
    "javascript:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "ftp://localhost/x",
    "http://localhost@evil.com",
    "http://user:pw@localhost:5173",
    "http://evil.com",
    "https://github.com/x",
    "http://localhost.evil.com",
    "http://localhost:5173/\nfoo",
    "http://localhost:5173/a b",
    "http://localhost:5173/\x00",
    "http://",
    "http:///path",
    "http://localhost:99999",
    "",
    "http://localhost/" + "a" * 2048,
    None,
    123,
])
def test_rejected(url):
    assert is_allowed_browser_url(url) is False


def test_length_boundary():
    base = "http://localhost/"
    assert is_allowed_browser_url(base + "a" * (2048 - len(base))) is True
    assert is_allowed_browser_url(base + "a" * (2049 - len(base))) is False


def test_normalize_maps_zero_host_to_loopback():
    assert normalize_browser_url("http://0.0.0.0:5173/x?y=1") == "http://127.0.0.1:5173/x?y=1"
    assert normalize_browser_url("http://0.0.0.0/") == "http://127.0.0.1/"
    assert normalize_browser_url("http://localhost:5173") == "http://localhost:5173"
    assert normalize_browser_url("http://[::1]:3000") == "http://[::1]:3000"
