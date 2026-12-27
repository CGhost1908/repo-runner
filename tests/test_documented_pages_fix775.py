"""Fix #775: README birden cok yerel sayfa yaziyorsa hepsi denenir; `.html` sayfasi da arayuzdur.

RustyRAG/RustyRAG (57fd447): kok 404, arayuz `/static/chat.html`; README ayrica `/swagger-ui/` ve baska hizmetin `/ui` adresini yaziyor.
"""
import asyncio
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from backend.services import documented_entry

README = ("- **Chat UI** - [x](http://localhost:8080/static/chat.html)\n- [y](http://localhost:8080/swagger-ui/)\n"
          "- **Docling UI** - [z](http://localhost:5001/ui)\ncurl http://localhost:8080/api/v1/x\n")


@pytest.fixture
def serve():
    servers = []

    def start(pages):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200 if self.path in pages else 404)
                self.send_header("content-type", "text/html")
                self.end_headers()

            def log_message(self, *_a):
                pass
        servers.append(HTTPServer(("127.0.0.1", 0), Handler))
        threading.Thread(target=servers[-1].serve_forever, daemon=True).start()
        return servers[-1].server_port
    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def _open(root, port, readme=README):
    (root / "README.md").write_text(readme, encoding="utf-8")
    return asyncio.run(documented_entry.open_path(root, port))


def test_the_page_this_app_serves_is_chosen(tmp_path, serve):
    assert _open(tmp_path, serve({"/static/chat.html", "/swagger-ui"})) == "/static/chat.html"


@pytest.mark.parametrize("pages", [set(), {"/ui", "/static/chat.html"}, {"/", "/static/chat.html"}])
def test_no_page_when_none_or_ambiguous_or_root_works(tmp_path, serve, pages):
    assert _open(tmp_path, serve(pages)) is None
