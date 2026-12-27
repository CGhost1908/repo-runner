"""Fix #131: sunucu israrla HTTP 500 donerse saglik kontrolu erken biter ve neden kaydedilir."""
import asyncio

import httpx
import pytest

from backend.services import process_runner as pr


class _Resp:
    headers, text = {}, ""  # Fix #839 hata sayfasini okur
    def __init__(self, code):
        self.status_code = code


def _client_returning(codes):
    it = iter(codes)

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, timeout=0.5):
            try:
                code = next(it)
            except StopIteration:
                code = codes[-1]
            if code is None:
                raise httpx.ConnectError("refused")
            return _Resp(code)
    return _Client


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(pr, "SERVER_ERROR_GRACE_S", 0.3)
    real_sleep = asyncio.sleep

    async def _sleep(_s):
        await real_sleep(0.01)
    monkeypatch.setattr(pr.asyncio, "sleep", _sleep)


def test_persistent_500_stops_early_and_is_recorded(fast, monkeypatch):
    monkeypatch.setattr(pr.httpx, "AsyncClient", _client_returning([500]))
    runner = pr.ProcessRunner()
    loop = asyncio.new_event_loop()
    try:
        start = loop.time()
        ok = loop.run_until_complete(runner.check_health(8000, timeout_seconds=30, run_id="r1"))
        assert ok is False
        assert loop.time() - start < 10
    finally:
        loop.close()
    assert runner.server_error("r1") == 500


def test_startup_503_then_200_is_healthy(fast, monkeypatch):
    monkeypatch.setattr(pr.httpx, "AsyncClient", _client_returning([None, 503, 503, 200]))
    runner = pr.ProcessRunner()
    assert asyncio.run(runner.check_health(8000, timeout_seconds=5, run_id="r2")) is True
    assert runner.server_error("r2") is None


def test_timeout_without_500_records_nothing(fast, monkeypatch):
    monkeypatch.setattr(pr.httpx, "AsyncClient", _client_returning([None]))
    runner = pr.ProcessRunner()
    assert asyncio.run(runner.check_health(8000, timeout_seconds=0.5, run_id="r3")) is False
    assert runner.server_error("r3") is None
