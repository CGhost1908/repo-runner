"""Fix #663: duyurulmayan yan port (HMR, devtools) uygulama diye benimsenmez; satirlar gercek gunluklerden."""
import asyncio
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.services import late_health, port_adoption as pa

LAUNCH = "--> Step 4 [FRONTEND :5173]: Launching $ yarn run dev --port 5173"
NUXT = ["[FRONTEND :5173] ● Building server (35.3s · 1m 07s)",
        "[FRONTEND :5173] ◆ Ready in 1m 08s  → \x1b]8;;http://127.0.0.1:5173/\x07http://127.0.0.1:5173/\x1b]8;;\x07"]  # activist :755-757


@pytest.mark.parametrize("line, port", [
    ("  ➜  Local:   http://localhost:3000/", 3000),                                      # opennavo/OpenNavo
    ("  ➜  Local:   http://localhost:4200/", 4200),                                      # shipkeepdev/shipkeep
    ("  > Local:    http://localhost:5173/", 5173),                                      # ApiVault (Nuxt 3)
    ("* Running on local URL:  http://0.0.0.0:7860", 7860),                              # stemsep
    ("console:dev: - Local:         http://localhost:3001", 3001),                       # openlane-ui
    ("Serving HTTP on :: port 8000 (http://[::]:8000/) ...", 8000),                      # bi-components
    ("INFO neo_forum: NeoForum listening bind=127.0.0.1:8080 db=neo_forum.db", 8080),    # neoforum
    ('starting service: "actix-web-service-127.0.0.1:80", workers: 16, listening on: 127.0.0.1:80', 80),  # hearth
    ("Server listening on port 4000", 4000),
])
def test_real_announcements_are_recognised(line, port):
    assert pa.announces(pa.clean_lines([line]), port)


@pytest.mark.parametrize("line, port", [
    ("Debugger listening on ws://127.0.0.1:9229/68ab840c", 9229),
    ("connect ECONNREFUSED 127.0.0.1:5432", 5432),
    ("[INFO] Process spawned (PID active). Awaiting port response: http://localhost:8301", 8301),
    ("$ yarn run dev --host 127.0.0.1:5173", 5173),
    ("  ➜  Local:   http://localhost:30001/", 3000),
])
def test_other_lines_are_not_announcements(line, port):
    assert not pa.announces(pa.clean_lines([line]), port)


def test_lines_of_other_services_and_older_attempts_are_ignored():
    logs = [LAUNCH, *NUXT, LAUNCH, "[BACKEND :8301] http://127.0.0.1:5173/ izinli kaynak", "[FRONTEND :5173] ● Bundling app"]
    assert pa.clean_lines(logs, 5173) == ["● Bundling app"]


class Runner:
    def __init__(self, opens_later=False, page=True):
        self.checked, self.later, self.page = [], opens_later, page

    async def check_health(self, port, timeout_seconds=5.0, run_id=None):
        self.checked.append(port)
        return port != 5173 or (self.later and self.checked.count(5173) > 1)

    def discover_listening_ports(self, key):
        return [5173, 9777]

    async def serves_page(self, port):
        return self.page


def _first_look(monkeypatch, runner, logs):
    monkeypatch.setattr(routes, "process_runner", runner)
    monkeypatch.setattr(pa, "QUIET_S", 0)
    monkeypatch.setitem(routes.active_runs, "r663", {"logs": logs})
    return asyncio.run(routes._health_with_port_discovery(5173, "r663:frontend", 1.0, logs.append))


def test_activist_keeps_the_requested_port(monkeypatch):
    logs = [LAUNCH, *NUXT]
    assert _first_look(monkeypatch, Runner(opens_later=True), logs) == (True, 5173)
    assert not any("[PORT]" in x for x in logs)


def test_announced_but_still_silent_port_is_left_to_the_late_watch(monkeypatch):
    runner = Runner()
    assert _first_look(monkeypatch, runner, [LAUNCH, *NUXT]) == (False, 5173) and 9777 not in runner.checked


def test_unannounced_port_needs_a_page(monkeypatch):
    logs = [LAUNCH, "[FRONTEND :5173] ● Bundling app"]
    assert _first_look(monkeypatch, Runner(page=False), list(logs)) == (False, 5173)
    assert _first_look(monkeypatch, Runner(page=True), list(logs)) == (True, 9777)  # muse-workspace: sessiz ama gercek arayuz


def _late(monkeypatch, logs, alts, page=True, opens_at=None, grow=False, budget=300.0):
    monkeypatch.setattr(late_health, "POLL_S", 0)
    now, adopted = [0.0], []

    async def check(port, timeout_seconds, run_id):
        now[0] += timeout_seconds
        if grow:
            logs.append(f"● Building server ({now[0]}s)")
        return port in alts or (opens_at is not None and now[0] >= opens_at)

    async def found():
        return list(alts)

    async def html(port):
        return page

    out = asyncio.run(late_health.watch(
        {"status": "running", "logs": logs}, "r", SimpleNamespace(poll=lambda: None), 5173, check, lambda m: None,
        lambda: None, lambda m: None, budget_s=budget, clock=lambda: now[0], discover=found, on_port=adopted.append, serves_page=html))
    return out, adopted, now[0]


def test_late_watch_waits_while_the_app_is_still_building(monkeypatch):
    assert _late(monkeypatch, ["● Bundling app"], [9777], opens_at=120, grow=True)[:2] == ("healthy", [])


def test_late_watch_ignores_the_hmr_socket(monkeypatch):
    assert _late(monkeypatch, ["VITE ready"], [24678], page=False, budget=100)[:2] == ("timeout", [])


def test_late_watch_adopts_quiet_page_and_prefers_the_announced_port(monkeypatch):
    assert _late(monkeypatch, ["Running muse-workspace.exe"], [7878])[:2] == ("healthy", [7878])
    out, adopted, took = _late(monkeypatch, ["Local: http://localhost:4200/"], [3999, 4200])
    assert (out, adopted) == ("healthy", [4200]) and took < pa.QUIET_S + 10


def test_wrong_announcement_does_not_block_forever(monkeypatch):
    out, adopted, took = _late(monkeypatch, ["Local: http://localhost:5173/", "API: http://localhost:3000"], [3000])
    assert (out, adopted) == ("healthy", [3000]) and took >= pa.REQUESTED_GRACE_S


@pytest.mark.parametrize("status, kind, ok", [
    (200, "text/html; charset=utf-8", True), (200, "application/json", False), (426, "text/plain", False),
    (404, "text/html", False), (302, "", True), (401, "text/html", True)])
def test_page_probe(status, kind, ok):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert asyncio.run(pa.serves_page(server.server_port)) is ok
    finally:
        server.shutdown()
        server.server_close()
