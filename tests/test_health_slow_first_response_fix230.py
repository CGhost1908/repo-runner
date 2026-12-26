"""Fix #230: port acik ama ilk yanit yavassa (php artisan serve: statamic, reviactyl/panel, project-real-estate)
istek yanit gelene kadar bekler; baglanti reddeden projelerde baglanti suresi 0.5 sn kalir.
Fix #840: eski basamakli (0.5/2/8 sn) iptal ve yeniden deneme TEK istege cevrildi (es zamanli ilk istek yok);
okuma suresi kalan toplam sureyle ve son basamakla (300 sn) sinirli, kabul olcutu ayni. Eslesme: tests/test_health_single_request_fix840.py."""
import asyncio

import httpx
import pytest

from backend.services import process_runner as pr


class _Resp:
    def __init__(self, code):
        self.status_code = code


connects: list = []


def _client(behaviour, seen):
    """behaviour(timeout, n) -> status kodu | None (ConnectError) | 'slow' (timeout asilirsa ReadTimeout)."""
    class _Client:
        n = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, timeout=0.5):
            seen.append((url, timeout.read))  # Fix #840: httpx.Timeout(read, connect=0.5)
            connects.append(timeout.connect)
            _Client.n += 1
            out = behaviour(timeout.read, _Client.n)
            if out is None:
                raise httpx.ConnectError("refused")
            if out == "readtimeout":
                raise httpx.ReadTimeout("slow")
            return _Resp(out)
    return _Client


@pytest.fixture
def fast(monkeypatch):
    real_sleep = asyncio.sleep

    async def _sleep(_s):
        await real_sleep(0.001)
    monkeypatch.setattr(pr.asyncio, "sleep", _sleep)


def _run(coro_factory):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro_factory())
    finally:
        loop.close()


def test_slow_first_response_gets_longer_per_request_timeout(fast, monkeypatch):
    seen = []
    connects.clear()
    # uygulama ilk yaniti 5 sn civari verir: tek istek yaniti bekler (0.5 ve 2 sn'de iptal edilip yeni istek yollanmaz)
    monkeypatch.setattr(pr.httpx, "AsyncClient", _client(lambda t, n: 200 if t >= 8.0 else "readtimeout", seen))
    ok = _run(lambda: pr.ProcessRunner().check_health(8301, timeout_seconds=900))
    assert ok is True
    assert len(seen) == 1 and seen[0][1] >= 8.0


def test_timeout_is_capped_and_bounded_by_remaining_total(fast, monkeypatch):
    seen = []
    monkeypatch.setattr(pr.httpx, "AsyncClient", _client(lambda t, n: "readtimeout", seen))
    # toplam 3 sn: 0.5, sonra kalan sureye (<=3) sinirli; hicbir istek kalan toplam sureyi asmaz
    assert _run(lambda: pr.ProcessRunner().check_health(8301, timeout_seconds=3)) is False
    assert max(t for _, t in seen) <= 3.0
    for _, t in seen[1:]:
        assert t <= 3.0
    seen.clear()
    monkeypatch.setattr(pr.httpx, "AsyncClient", _client(lambda t, n: "readtimeout", seen))
    # uzun toplam: basamak tavani 300 sn (Fix #424)
    loop = asyncio.new_event_loop()
    try:
        async def _go():
            return await asyncio.wait_for(pr.ProcessRunner().check_health(8301, timeout_seconds=900), 0.2)
        with pytest.raises(asyncio.TimeoutError):
            loop.run_until_complete(_go())
    finally:
        loop.close()
    assert max(t for _, t in seen) == 300.0


def test_5xx_still_not_healthy_and_status_rule_unchanged(fast, monkeypatch):
    seen = []
    connects.clear()
    monkeypatch.setattr(pr.httpx, "AsyncClient", _client(lambda t, n: 502, seen))
    assert _run(lambda: pr.ProcessRunner().check_health(8301, timeout_seconds=1.0)) is False
    assert set(connects) == {0.5}


def test_unaffected_projects_keep_half_second_timeout(fast, monkeypatch):
    seen = []
    connects.clear()
    # baglanti reddi (uygulama henuz acmadi) sonra 200: istek basina sure hep 0.5, url listesi ayni
    monkeypatch.setattr(pr.httpx, "AsyncClient", _client(lambda t, n: None if n <= 4 else 200, seen))
    assert _run(lambda: pr.ProcessRunner().check_health(8301, timeout_seconds=60)) is True
    assert set(connects) == {0.5}  # baglanti suresi 0.5 sn kaldi
    assert {u for u, _ in seen} == {"http://127.0.0.1:8301", "http://localhost:8301"}


@pytest.mark.parametrize("per_request", [19.0, 45.0, 89.0])
def test_single_threaded_server_with_abandoned_requests_is_reached(monkeypatch, per_request):
    """Fix #424: project-real-estate gunlugu `/ .... ~ 19s` ile `~ 1m 29s` arasi. Tek is parcacikli `artisan serve` terk
    edilen istekleri de isler; 30 sn'lik istekler kuyrugu surekli uzatiyor, 900 sn'de hic yanit alinamiyordu."""
    clock = {"now": 0.0, "busy_until": 0.0}

    class _Loop:
        @staticmethod
        def time():
            return clock["now"]

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, timeout=0.5):
            timeout = timeout.read
            clock["busy_until"] = max(clock["busy_until"], clock["now"]) + per_request  # sira bekler, iptal edilse de islenir
            if clock["busy_until"] - clock["now"] > timeout:
                clock["now"] += timeout
                raise httpx.ReadTimeout("slow")
            clock["now"] = clock["busy_until"]
            return _Resp(200)

    async def _sleep(s):
        clock["now"] += s
    monkeypatch.setattr(pr.asyncio, "get_running_loop", lambda: _Loop)
    monkeypatch.setattr(pr.asyncio, "sleep", _sleep)
    monkeypatch.setattr(pr.httpx, "AsyncClient", _Client)
    coro = pr.ProcessRunner().check_health(8301, timeout_seconds=900)
    with pytest.raises(StopIteration) as done:
        coro.send(None)  # gercek dongu yok: tum beklemeler sahte
    assert done.value.value is True and clock["now"] < 900
