"""Fix #840 (OregonDigital/OD2 d6b739b.log:2262-2267): ilk sayfasini hazirlayan (tembel yuklemeli) sunucuya saglik yoklamasi
yanit gelene kadar TEK ve sirali istek gonderir. Eskiden 0.5/2/8 sn'de iptal edilip yenisi yollaniyordu; iptal edilen istek
sunucuda surdugunden gelistirme kipindeki Rails 3 es zamanli ilk istekle sinif yukleme yarisina girdi (LoadError, 500).

Agsiz: sahte saat ve sahte HTTP. Sunucu modeli: ilk istek `load_s` surer; ondan once gelen her yeni istek ES ZAMANLI sayilir."""
import httpx
import pytest

from backend.services import process_runner as pr


class _Resp:
    headers, text = {}, ""

    def __init__(self, code):
        self.status_code = code


def _drive(monkeypatch, *, load_s=0.0, refused=0, final=200, total=900.0):
    """Sahte saatle check_health surer; (sonuc, istek sayisi, en yuksek es zamanli istek, gecen sure) doner."""
    clock = {"now": 0.0}
    busy_until = []  # her istegin sunucuda bitecegi an (iptal edilse de surer)
    stats = {"requests": 0, "max_inflight": 0}

    class _Loop:
        @staticmethod
        def time():
            return clock["now"]

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, timeout):
            stats["requests"] += 1
            if stats["requests"] <= refused:
                clock["now"] += 0.01
                raise httpx.ConnectError("refused")
            now = clock["now"]
            inflight = 1 + sum(1 for t in busy_until if t > now)  # bu istek + sunucuda suren onceki istekler
            stats["max_inflight"] = max(stats["max_inflight"], inflight)
            done = now + load_s
            busy_until.append(done)
            if done - now > timeout.read:
                clock["now"] += timeout.read
                raise httpx.ReadTimeout("slow")
            clock["now"] = done
            return _Resp(final)

    async def _sleep(s):
        clock["now"] += s

    monkeypatch.setattr(pr.asyncio, "get_running_loop", lambda: _Loop)
    monkeypatch.setattr(pr.asyncio, "sleep", _sleep)
    monkeypatch.setattr(pr.httpx, "AsyncClient", _Client)
    coro = pr.ProcessRunner().check_health(8308, timeout_seconds=total)
    with pytest.raises(StopIteration) as done:
        coro.send(None)  # gercek dongu yok: tum beklemeler sahte
    return done.value.value, stats["requests"], stats["max_inflight"], clock["now"]


@pytest.mark.parametrize("load_s", [10.6, 19.0, 45.0, 89.0])
def test_slow_first_page_gets_a_single_request_and_is_reached(monkeypatch, load_s):
    """OD2: ilk istek ~10 sn'de hazirlandi (`Completed 500 ... in 10615ms`); es zamanli istek yok, tek istek yaniti alir."""
    ok, requests, concurrent, elapsed = _drive(monkeypatch, load_s=load_s)
    assert ok is True
    assert requests == 1 and concurrent == 1
    assert elapsed < 900.0


def test_never_more_than_one_request_even_if_the_server_never_answers(monkeypatch):
    """Yanit hic gelmezse istek tavana (300 sn) kadar beklenir; tavandan once ikinci istek yollanmaz."""
    ok, requests, concurrent, elapsed = _drive(monkeypatch, load_s=10_000.0, total=600.0)
    assert ok is False
    assert concurrent <= 2  # yalniz 300 sn'lik tavan dolunca bir sonraki istek; 0.5/2/8/30 sn'de yigin yok
    assert requests <= 3  # 600 sn / 300 sn tavan: 0.5/2/8/30 sn'lik yigin YOK
    assert elapsed <= 600.0 + 1.0


def test_timeout_values_are_not_raised(monkeypatch):
    """Bekleme DEGERLERI artmadi: tavan eski son basamak, baglanti 0.5 sn, toplam sure cagiranin verdigi sure."""
    t = pr.ProcessRunner._single_request_timeout(900.0, 0.0)
    assert t.read == pr.SLOW_REQUEST_TIMEOUT_STEPS[-1] == 300.0 and t.connect == pr.BASE_REQUEST_TIMEOUT_S
    assert pr.ProcessRunner._single_request_timeout(3.0, 1.0).read == 2.0  # kalan toplam sureyi asmaz
    assert pr.ProcessRunner._single_request_timeout(3.0, 2.9).read == pr.BASE_REQUEST_TIMEOUT_S


@pytest.mark.parametrize("name,refused,final", [
    ("jsonrpc-rails", 0, 200),   # ilk istek 200
    ("moneygun", 0, 302),        # kok 302 -> /session/new: karar degismez (Fix #803), tek istek
    ("Sat_9am_5km", 2, 200),     # port henuz kapali (2 baglanti reddi), sonra tek istek 200
])
def test_single_request_success_shapes_are_kept(monkeypatch, name, refused, final):
    ok, requests, concurrent, _ = _drive(monkeypatch, refused=refused, final=final)
    assert ok is True, name
    assert requests == refused + 1 and concurrent == 1


def test_500_is_still_not_success_and_stays_sequential(monkeypatch):
    """Basari olcutu gevsemedi: 500 saglikli sayilmaz; istekler yine sirali (SERVER_ERROR_GRACE_S sonra biter)."""
    ok, requests, concurrent, elapsed = _drive(monkeypatch, final=500)
    assert ok is False
    assert concurrent == 1
    assert elapsed >= pr.SERVER_ERROR_GRACE_S
