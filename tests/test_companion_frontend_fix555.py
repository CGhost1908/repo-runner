"""Fix #555/#556: arka uc saglikli ama kok 404 -> ayri klasordeki arayuz kosuya eklenir; gec bulunan port kaydedilir."""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import companion_frontend as companion
from backend.services import late_health
from backend.services.detector import StackDetector

VITE = {"scripts": {"dev": "vite"}, "devDependencies": {"vite": "7"}}
VITE_PROXY = "export default { server: { port: 8888, proxy: { '/api': { target: 'http://localhost:8080' } } } }"


def _repo(root, files):
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")
    return root


def _plan(root):
    return companion.plan(root, root, 8301, StackDetector().analyze)


@pytest.fixture
def server():
    """Kok 404, /scout HTML donen gercek arka uc."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            page = self.path == "/scout"
            self.send_response(200 if page else 404)
            self.send_header("Content-Type", "text/html" if page else "application/json")
            self.end_headers()
            self.wfile.write(b"ok" if page else b"{}")

        def log_message(self, *_args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_port
    httpd.shutdown()


@pytest.mark.parametrize("files,rel,backend_port", [
    ({"go.mod": "module a", "web/package.json": VITE, "web/vite.config.ts": VITE_PROXY}, "web", 8080),  # cilikube
    ({"frontend/kairos-ui/package.json": VITE, "frontend/kairos-ui/.env.example": "VITE_API_URL=http://127.0.0.1:5900\n",
      "examples/ws/package.json": VITE}, "frontend/kairos-ui", 5900),  # kairos-rs
    ({"frontend/package.json": VITE, ".env.example": "VITE_BACKEND_URL=http://localhost:5000\n"
      "LITELLM_BASE_URL=\"http://localhost:4000\"\nRAPID_MLX_BASE_URL=\"http://localhost:8000/v1\"\n"}, "frontend", 5000),  # PageLM
    ({"dashboard/package.json": {"scripts": {"dev": "next dev -p 3001"}, "dependencies": {"next": "15"}},
      "dashboard/.env.example": "API_INTERNAL_URL=http://localhost:3000\n"}, "dashboard", 3000),  # Stratum
])
def test_separate_ui_and_its_backend_port_are_found(tmp_path, files, rel, backend_port):
    ui = _plan(_repo(tmp_path, files))
    assert (ui.rel, ui.backend_port) == (rel, backend_port) and ui.run and ui.port != 8301


def test_aspnet_certificate_prestart_is_skipped(tmp_path):  # emonney/QuickApp: ana makinede sertifika uretilmez
    package = {"scripts": {"start": "run-script-os", "prestart": "node aspnetcore-https"}, "devDependencies": {"@angular/cli": "21"}}
    assert _plan(_repo(tmp_path, {"quickapp.client/package.json": package})).run.startswith("npx ng serve")


@pytest.mark.parametrize("files", [
    {"web/package.json": VITE, "admin/package.json": VITE},                                                 # belirsiz
    {"desktop/package.json": VITE, "docs/package.json": VITE, "examples/web/package.json": VITE},
    {"client/package.json": {"scripts": {"dev": "electron ."}, "devDependencies": {"vite": "7", "electron": "31"}}},
    {"client/package.json": {"scripts": {"build": "tsc"}, "devDependencies": {"vite": "7"}}},
])
def test_ambiguous_or_non_web_packages_are_ignored(tmp_path, files):
    assert companion.find_dir(_repo(tmp_path, files), tmp_path) is None


def test_forward_reaches_the_backend(server):
    async def go():
        bridge = await companion.forward(0, server)
        port = bridge.sockets[0].getsockname()[1]
        try:
            assert bridge.sockets[0].getsockname()[0] == "127.0.0.1"
            return await companion.root_is_missing(port)
        finally:
            bridge.close()

    assert asyncio.run(go()) is True


class _Proc:
    returncode = None

    def poll(self):
        return None


def _pipeline(root, monkeypatch, port, health, ui_health=True, late=False):
    """Gercek hattin sonunda arayuz ekleniyor mu: (kosu kaydi, baslatilanlar, durdurulanlar)."""
    started, stopped, tasks, run_id = [], [], [], "t555"
    runner = routes.process_runner
    monkeypatch.setattr(runner, "start", lambda key, cmd, cwd, **k: started.append((key, cmd, Path(cwd).name)) or _Proc())
    monkeypatch.setattr(runner, "stop", lambda key, *a: stopped.append(key) or True)
    monkeypatch.setattr(runner, "free_port", lambda *a, **k: None)
    monkeypatch.setattr(runner, "check_health", health)
    monkeypatch.setattr(runner, "discover_listening_ports", lambda *_a: [port])

    async def page(_port):  # Fix #663: sahte port HTML sunuyor
        return True

    monkeypatch.setattr(runner, "serves_page", page)
    monkeypatch.setattr(late_health.port_adoption, "QUIET_S", 0)
    monkeypatch.setattr(routes.env_manager, "install_dependencies", lambda *a, **k: True)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", lambda *a, **k: None)
    monkeypatch.setattr(late_health, "start", tasks.append)

    async def port_health(asked, key, *_a):
        return (ui_health, asked) if key.endswith(":frontend") else (not late, asked)

    monkeypatch.setattr(routes, "_health_with_port_discovery", port_health)

    async def go():
        await routes._execute_pipeline(run_id, RunRequest(
            local_path=str(root), port=8302 if late else port, custom_run_command="python main.py"))
        if late:
            await tasks.pop(0)
        for task in tasks:
            task.close()

    routes.active_runs[run_id] = {"status": StatusEnum.CLONING, "logs": [], "port": port, "framework": None, "is_healthy": False}
    try:
        asyncio.run(go())
        return routes.active_runs[run_id], started, stopped
    finally:
        routes.active_runs.pop(run_id, None)


async def _healthy(*_a, **_k):
    return True


def test_pipeline_opens_the_ui_next_to_the_backend(tmp_path, monkeypatch, server):
    _repo(tmp_path, {"main.py": "print(1)\n", "web/package.json": VITE})
    run, started, stopped = _pipeline(tmp_path, monkeypatch, server, _healthy)
    assert [key for key, *_ in started] == ["t555", "t555:frontend"] and started[1][2] == "web", run["logs"]
    assert run["is_healthy"] and run["open_port"] == 5173 and run["ports"] == [server, 5173]
    assert run["services"][-1]["role"] == "frontend" and stopped == []


def test_failed_ui_keeps_the_backend_success(tmp_path, monkeypatch, server):
    _repo(tmp_path, {"main.py": "print(1)\n", "web/package.json": VITE})
    run, _, stopped = _pipeline(tmp_path, monkeypatch, server, _healthy, ui_health=False)
    assert run["is_healthy"] and "open_port" not in run and stopped == ["t555:frontend"]


def test_late_adopted_port_is_recorded(tmp_path, monkeypatch, server):  # Fix #556: qwen-tts-webui
    _repo(tmp_path, {"main.py": "print(1)\n"})

    async def only_own_port(asked, *_a, **_k):
        return asked == server

    run, *_ = _pipeline(tmp_path, monkeypatch, server, only_own_port, late=True)
    assert run["is_healthy"] and run["port"] == run["open_port"] == server
    assert any(line.endswith(f"live at http://localhost:{server}") for line in run["logs"])


def test_documented_page_path_is_reported(tmp_path, monkeypatch, server):  # Fix #558: therealpan/scout
    _repo(tmp_path, {"main.py": "print(1)\n", "README.md": "Scout answers on `http://localhost:8710/scout`.\n"})
    run, *_ = _pipeline(tmp_path, monkeypatch, server, _healthy)
    assert run["is_healthy"] and run["open_path"] == "/scout"
