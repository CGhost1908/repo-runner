"""Fix #683: gec izlemede yavas sayfa kesilmeden beklenir; #683: surekli 5xx "yanit vermedi" diye raporlanmaz."""
import asyncio
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.services import late_health
from backend.services.process_runner import ProcessRunner

ALIVE = SimpleNamespace(poll=lambda: None)


async def _serve(delay, status=200):
    """127.0.0.1'de, isletim sisteminin verdigi bos portta (port 0) dinler; HER istegi `delay` sn sonra yanitlar.

    Onceki surum yalniz ::1'de dinliyordu: urun once 127.0.0.1'i dener ve Windows kapali yerel porta baglantiyi ~2.1 sn'de
    reddeder; 503 testinin 3 sn'lik butcesinde pay ~0.9 sn kaliyor, tam kosudaki yukte asiliyordu. Test sayfanin YAVASLIGINI
    olcer, adres ailesi reddini degil; bu yuzden ilk denenen adres hemen yanit verir."""
    cut = []

    async def handle(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        try:
            await asyncio.wait_for(reader.read(1), delay)
            cut.append(1)
        except asyncio.TimeoutError:
            writer.write(f"HTTP/1.1 {status} X\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok".encode())
            await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1], cut


def _watch(delay, status=200, budget=6.0, proc=ALIVE):
    async def go():
        server, port, cut = await _serve(delay, status)
        runner, logs, healthy = ProcessRunner(), [], []
        run = {"status": "running", "logs": []}
        try:
            out = await late_health.watch(run, "r", proc, port, runner.check_health, logs.append, lambda: healthy.append(1),
                                          logs.append, budget_s=budget, window_s=1.0, **late_health.answer_hooks(runner, "r"))
        finally:
            server.close()
        return out, logs, healthy, cut, run
    return asyncio.run(go())


def test_page_slower_than_the_window_is_accepted():
    # Fix #837'den beri sabirli istek beklerken pencere istegi gonderilmez; kesilen istek artik kosul degil
    out, _, healthy, _, _ = _watch(delay=2.5)
    assert out == "healthy" and healthy == [1]


def test_persistent_503_is_reported_with_its_status():
    # opennavo/OpenNavo: API yokken ana sayfa bilerek 503 (apps/web/app/plugins/ssr-errors.server.ts)
    out, logs, healthy, _, run = _watch(delay=0.0, status=503, budget=3.0)
    assert out == "timeout" and not healthy and run["health_timeout"] is True          # olcut gevsemedi
    assert "HTTP 503" in logs[-1] and "yanıt vermedi" not in logs[-1]
    from tools.trials import classify
    assert classify.classify_log(["  > Local:   http://localhost:3000/", logs[-1]], "health") == "server_error_5xx"


def test_silent_port_keeps_the_old_message():
    async def go():
        logs = []
        runner = ProcessRunner()
        out = await late_health.watch({"status": "running", "logs": []}, "r", ALIVE, 1, runner.check_health, logs.append,
                                      lambda: None, logs.append, budget_s=1.5, window_s=0.5, **late_health.answer_hooks(runner, "r"))
        return out, logs
    out, logs = asyncio.run(go())
    assert out == "timeout" and "portu yanıt vermedi" in logs[-1]


def test_hooks_are_optional_and_both_flows_pass_them(monkeypatch):
    assert late_health.answer_hooks(SimpleNamespace(), "r") == {}
    seen = {}

    async def fake(*a, **k):
        seen.update(k)
        return "timeout"

    monkeypatch.setattr(late_health, "watch", fake)
    monkeypatch.setattr(routes, "process_runner", ProcessRunner())
    monkeypatch.setattr(routes, "active_runs", {"r": {"logs": []}})
    svc = SimpleNamespace(role="backend", port=8301)
    asyncio.run(routes._service_late_watch("r", "r:b", svc, ALIVE, 0, 5.0, lambda m: None))
    assert callable(seen["answer"]) and callable(seen["last_status"])
    import inspect
    assert inspect.getsource(routes._execute_pipeline).count("late_health.answer_hooks(process_runner, run_id)") == 1
