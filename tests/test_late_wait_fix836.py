"""Fix #836/#837: dongu tek servisli kosunun ek bekleme sozunu tutar; sabirli istek beklerken yeni istek yigilmaz (OD2)."""
import asyncio
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from backend.services import late_health, process_runner
from tools.trials.loop import wait_for_run

SPAWNED = late_health.SPAWNED_MARKER + ": http://localhost:8308"


def test_promise_lines():
    assert late_health.promised_wait(SPAWNED) == 300
    assert late_health.promised_wait(late_health.late_wait_line("backend", 8308, 120)) == 120
    assert late_health.promised_wait("GET / 200") is None and late_health.promised_wait(None) is None


def test_loop_waits_for_the_late_watch_of_a_container():
    now = {"t": 0.0}
    logs = ["$ docker run --rm app", "--> Performing port health check..."]

    def status():
        if now["t"] >= 940 and SPAWNED not in logs:
            logs.append(SPAWNED)
        return {"status": "running", "logs": list(logs), "is_healthy": now["t"] >= 1200}

    st, _, timed_out, _ = wait_for_run(status, clock=lambda: now["t"], sleep=lambda s: now.__setitem__("t", now["t"] + s))
    assert st["is_healthy"] and not timed_out


def test_only_one_request_while_the_patient_one_waits():
    seen = {"now": 0, "most": 0}
    lock = threading.Lock()

    class Slow(BaseHTTPRequestHandler):
        def do_GET(self):
            with lock:
                seen["now"] += 1
                seen["most"] = max(seen["most"], seen["now"])
            time.sleep(3)
            with lock:
                seen["now"] -= 1
            try:
                self.send_response(200)
                self.end_headers()
            except OSError:
                pass

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    runner = process_runner.ProcessRunner()
    port = server.server_address[1]

    async def both():
        patient = asyncio.create_task(runner.wait_answer(port, "r"))
        await asyncio.sleep(0.05)
        await runner.check_health(port, timeout_seconds=2.8, run_id="r")
        return await patient

    try:
        assert asyncio.run(both()) is True
        assert seen["most"] == 1
        assert runner._patient_since == {}
    finally:
        server.shutdown()


def test_a_request_that_never_ends_stops_blocking_the_others():
    runner = process_runner.ProcessRunner()
    runner._patient_since["r"] = 0.0
    assert runner._patient_request_running("r", 10.0)
    assert not runner._patient_request_running("r", process_runner.PATIENT_ALONE_S + 1)
