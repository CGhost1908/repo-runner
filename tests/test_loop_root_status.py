"""Dongu, basari kaydina kok adresin HTTP yanit kodunu yazar: urun 404'u de "ayakta" sayar, olcum bunu ayirabilmeli."""
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tools.trials import loop
from tools.trials.loop import failed_services, late_frontend_ports, root_statuses


@pytest.fixture
def server():
    def start(code: int) -> int:
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(code)
                self.end_headers()

            def log_message(self, *args):
                pass

        srv = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        started.append(srv)
        return srv.server_port

    started: list[HTTPServer] = []
    yield start
    for srv in started:
        srv.shutdown()
        srv.server_close()


def test_records_404_of_root(server):
    port = server(404)
    assert root_statuses({"port": port}, 1) == {str(port): 404}


def test_records_every_service_port(server):
    api, web = server(404), server(200)
    assert root_statuses({"port": api, "ports": [api, web]}, 1) == {str(api): 404, str(web): 200}


def test_falls_back_to_requested_port(server):
    port = server(200)
    assert root_statuses({}, port) == {str(port): 200}


def test_closed_port_is_none(server):
    assert root_statuses({"port": 1}, 1) == {"1": None}


def test_server_listening_only_on_ipv6_localhost():
    class V6Server(HTTPServer):
        address_family = socket.AF_INET6

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    srv = V6Server(("::1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert root_statuses({"port": srv.server_port}, 1) == {str(srv.server_port): 200}
    finally:
        srv.shutdown()
        srv.server_close()


def test_failed_services_lists_services_that_never_answered():
    logs = ["[SUCCESS] Frontend (FRONTEND) is live at http://localhost:5173",
            "[ERROR] Backend Service (DJANGO) (BACKEND) failed to respond on port :8308."]
    assert failed_services(logs) == ["Backend Service (DJANGO) (BACKEND):8308"]
    assert failed_services(logs[:1]) == []

def test_documented_page_is_measured_too(server):
    """therealpan/scout: kok 404, arayuz /scout yolunda (Fix #558)."""
    port = server(200)
    assert root_statuses({"port": port, "open_path": "/scout"}, 1) == {str(port): 200, f"{port}/scout": 200}


def test_late_frontend_port_is_leased(tmp_path):
    """CaviraOSS/PageLM: arayuz arka uctan sonra acilir (Fix #555); iki deneme ayni 5173'u kullanmamali."""
    ui = tmp_path / "frontend"
    ui.mkdir()
    (ui / "package.json").write_text('{"scripts": {"dev": "vite"}, "devDependencies": {"vite": "7.0.0"}}', encoding="utf-8")
    assert late_frontend_ports({"path": str(tmp_path), "services": []}, 8301) == {5173}
    assert late_frontend_ports({"path": str(tmp_path), "services": [{}, {}]}, 8301) == set()


def test_no_late_frontend_means_no_lease(tmp_path, monkeypatch):
    assert late_frontend_ports({"path": str(tmp_path)}, 8301) == set()
    monkeypatch.setattr(loop.companion_frontend, "plan", lambda *a: (_ for _ in ()).throw(OSError("x")))
    assert late_frontend_ports({"path": str(tmp_path)}, 8301) == {5173}
