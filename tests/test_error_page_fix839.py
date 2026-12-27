"""Fix #839: HTTP 5xx sayfasinin soyledigi neden gunluge tek satir olarak yazilir (capell-app/capell)."""
import asyncio
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from backend.services import error_page, process_runner

LARAVEL = ("<!DOCTYPE html><html><head><title>Laravel</title></head><body><h1>Illuminate\\Database\\QueryException</h1>"
           "<h2>SQLSTATE[42S02]: Base table or view not found: &#039;sites&#039;</h2><pre>APP_KEY=base64:abc</pre></body></html>")


@pytest.mark.parametrize("kind, body, expected", [
    ("text/html", LARAVEL, "Illuminate\\Database\\QueryException | SQLSTATE[42S02]: Base table or view not found: 'sites'"),
    ("text/html", "<title>Server Error</title><h1>500</h1>", ""),
    ("application/json", '{"error": {"message": "relation users does not exist"}}', "relation users does not exist"),
    ("application/json", "[1]", ""),
    ("text/plain", "\npanic: no such table: users\nstack", "panic: no such table: users"),
    ("text/html", "", ""),
])
def test_reason(kind, body, expected):
    assert error_page.reason(kind, body) == expected


def test_secrets_are_masked_and_the_line_is_short():
    out = error_page.reason("text/plain", "cannot connect postgres://app:hunter2@db/x password=s3cret " + "x" * 900)
    assert "hunter2" not in out and "s3cret" not in out and len(out) <= error_page.MAX_CHARS


def test_health_check_keeps_the_reason(monkeypatch):
    class Broken(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(500)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(LARAVEL.encode())

        def log_message(self, *args):
            pass

    monkeypatch.setattr(process_runner, "SERVER_ERROR_GRACE_S", 0.5)
    server = HTTPServer(("127.0.0.1", 0), Broken)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        runner = process_runner.ProcessRunner()
        assert not asyncio.run(runner.check_health(server.server_address[1], timeout_seconds=3, run_id="r"))
        assert runner.server_error("r") and "SQLSTATE[42S02]" in runner.error_page_reason("r")
    finally:
        server.shutdown()
