"""Fix #641: srtab/daiv (3d009b6) https kokune ilk yanit 8 sn'yi asti; https denemesi sabit 0,5 sn'de kesiliyordu."""
import asyncio

import httpx
import pytest

from backend.services import process_runner as pr


def _client(needed: float, error, seen: list):
    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, timeout=0.5):
            if url.startswith("http://"):
                raise httpx.RemoteProtocolError("tls bekleniyordu")
            seen.append(timeout)
            if timeout < needed:
                raise error("yavas")
            return httpx.Response(200)

    return Client


@pytest.mark.parametrize("error", [httpx.ReadTimeout, httpx.ConnectTimeout])
def test_slow_https_answer_gets_longer_steps(monkeypatch, error):
    seen: list[float] = []
    monkeypatch.setattr(pr.httpx, "AsyncClient", _client(5.0, error, seen))
    runner = pr.ProcessRunner()
    runner._https_ports["r"] = {8301}
    assert asyncio.run(runner.check_health(8301, timeout_seconds=30.0, run_id="r")) is True
    assert seen[0] == pr.BASE_REQUEST_TIMEOUT_S and seen[-1] >= 5.0 and len(seen) == 3


def test_refused_https_stays_quick(monkeypatch):
    seen: list[float] = []
    monkeypatch.setattr(pr.httpx, "AsyncClient", _client(5.0, httpx.ConnectError, seen))
    runner = pr.ProcessRunner()
    runner._https_ports["r"] = {8301}
    assert asyncio.run(runner.check_health(8301, timeout_seconds=1.5, run_id="r")) is False
    assert set(seen) == {pr.BASE_REQUEST_TIMEOUT_S}


def test_https_announced_during_the_wait_is_probed(monkeypatch):
    """Fix #642: konteynerin 900 sn'lik tek beklemesi https satirindan once basladi; adres bekleme bitene dek hic denenmedi."""
    monkeypatch.setattr(pr.httpx, "AsyncClient", _client(0.0, httpx.ReadTimeout, []))
    runner = pr.ProcessRunner()

    async def scenario():
        asyncio.get_running_loop().call_later(1.2, lambda: runner._https_ports.update({"r": {8301}}))
        return await runner.check_health(8301, timeout_seconds=6.0, run_id="r")

    assert asyncio.run(scenario()) is True
