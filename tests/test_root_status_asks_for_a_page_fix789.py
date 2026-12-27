"""Fix #789: kok durumu tarayici gibi sorulur (kromatv/kroma basliksiz istege 404 veriyordu)."""
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from tools.trials.loop import root_statuses


class _PageOnlyForBrowsers(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if "text/html" in self.headers.get("Accept", "") else 404)
        self.end_headers()

    def log_message(self, *args):
        pass


def test_page_served_only_to_browsers_is_seen():
    server = HTTPServer(("127.0.0.1", 0), _PageOnlyForBrowsers)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_port
        assert root_statuses({"port": port}, port) == {str(port): 200}
    finally:
        server.shutdown()
