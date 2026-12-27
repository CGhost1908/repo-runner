"""Fix #559: kapsayicidaki `dev` arka uc + vite aciyorsa vite portu da yayimlanir ve acilan adres o olur."""
import asyncio
import json
import shlex
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import command_risk
from backend.services.container_ui_port import UiPort, ui_port, with_forwarder
from backend.services.node_pm import containerize_node_service

ROOT = {  # usetrmnl/kuroshiro package.json
    "dev": 'dotenv -- concurrently -k -n FRONTEND,BACKEND -c blue,green "pnpm run dev:ui" "pnpm run dev:api"',
    "dev:api": "pnpm --filter ./packages/api start:dev",
    "dev:ui": "wait-on tcp:${KUROSHIRO_PORT:-3000} && pnpm --filter ./packages/ui dev"}
SERVICE = {"id": "backend", "role": "backend", "framework": "node", "working_dir": ".", "port": 8308,
           "install_command": "pnpm install", "run_command": "pnpm run dev"}


def _repo(root, scripts=None, ui=None, config="export default { server: { proxy: { '/api': 'x' } } }"):
    packages = {".": scripts or ROOT, "packages/api": {"start:dev": "nest start --watch"}, "packages/ui": ui or {"dev": "vite"}}
    for rel, body in packages.items():
        (root / rel).mkdir(parents=True, exist_ok=True)
        (root / rel / "package.json").write_text(json.dumps({"name": f"app-{rel[-2:]}", "scripts": body}), encoding="utf-8")
    (root / "packages/ui/vite.config.ts").write_text(config, encoding="utf-8")
    return root


def test_vite_port_is_published_from_the_container(tmp_path):
    svc = containerize_node_service(SERVICE, _repo(tmp_path), 26)
    argv = shlex.split(svc["run_command"])
    assert [argv[i + 1] for i, t in enumerate(argv) if t == "-p"] == ["8308:8308", "9308:15173"]
    assert svc["extra_ports"] == {"ui": 9308}
    assert "connect(5173," in argv[-1] and "& pnpm run dev --host 0.0.0.0; }" in argv[-1]
    assert command_risk.gate([svc["run_command"]], None) is None


@pytest.mark.parametrize("ui,config,vite", [
    ({"dev": "vite --port 4000"}, "", 4000), ({"dev": "vite"}, "export default { server: { port: 1234 } }", 1234)])
def test_declared_vite_port_is_used(tmp_path, ui, config, vite):
    assert ui_port(_repo(tmp_path, ui=ui, config=config), "pnpm run dev", 8308).vite == vite


@pytest.mark.parametrize("scripts,ui", [
    ({"dev": "vite"}, None),                                                      # yalniz arayuz: ana port odur
    ({"dev": 'concurrently "pnpm run a" "pnpm run b"', "a": "node a.js", "b": "node b.js"}, None),
    (ROOT, {"dev": "vite build --watch"}),                                        # sunucu degil
])
def test_other_scripts_publish_one_port(tmp_path, scripts, ui):
    svc = containerize_node_service(SERVICE, _repo(tmp_path, scripts, ui), 26)
    assert svc["run_command"].count(" -p ") == 1 and "extra_ports" not in svc


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(not (shutil.which("node") and shutil.which("bash")), reason="node ve bash gerekir")
def test_forwarder_script_really_forwards():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"vite")

        def log_message(self, *_args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    inner = _free_port()
    script = with_forwarder("sleep 1", UiPort(0, inner, httpd.server_port)).split("'")[1]
    proc = subprocess.Popen(["node", "-e", script])
    try:
        for _ in range(50):
            try:
                assert urllib.request.urlopen(f"http://127.0.0.1:{inner}/", timeout=2).read() == b"vite"
                return
            except OSError:
                time.sleep(0.1)
        pytest.fail("iletici yanit vermedi")
    finally:
        proc.kill()
        httpd.shutdown()


@pytest.mark.parametrize("answers", [True, False])
def test_opened_address_is_the_ui(monkeypatch, tmp_path, answers):
    async def wait(port, *_a):
        return answers and port == 9308

    monkeypatch.setattr(routes, "_wait_port", wait)
    run = {"status": StatusEnum.RUNNING, "logs": [], "port": 8308, "services": [{**SERVICE, "extra_ports": {"ui": 9308}}]}
    routes.active_runs["t559"] = run
    try:
        opened = asyncio.run(routes._attach_frontend(
            "t559", RunRequest(local_path=str(tmp_path), port=8308), tmp_path, tmp_path, run["logs"].append))
    finally:
        routes.active_runs.pop("t559", None)
    assert opened is answers and run.get("open_port") == (9308 if answers else None)
