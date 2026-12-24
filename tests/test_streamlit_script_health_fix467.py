"""Fix #467: Streamlit betigi istisna atiyorsa 200 donen sayfa basari sayilmaz; desteklemeyen surumde davranis ayni.

Yerel http.server Streamlit'in ucunu (govde ve durum kodlari kaynaktaki gibi) taklit eder; surec ve ag yok.
"""
import asyncio
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.services import process_runner as prm
from backend.services import streamlit_health as sh


@pytest.fixture
def server():
    answers: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            code, body = answers.get(self.path, (404, "not found") if "health" in self.path else (200, "<html>"))
            self.send_response(code)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_port, answers
    srv.shutdown()
    srv.server_close()


@pytest.mark.parametrize("path,code,body,failed", [
    ("/_stcore/script-health-check", 503, "error", True),
    ("/script-health-check", 503, "error", True),            # 1.12
    ("/_stcore/script-health-check", 503, "timeout", False),  # uzun betik ya da eski surumde st.stop()
    ("/_stcore/script-health-check", 200, "ok", False),
    ("/", 200, "<html>", False),                              # uc yok (eski surum / denetim kapali)
])
def test_only_a_script_exception_is_a_failure(server, path, code, body, failed):
    port, answers = server
    answers[path] = (code, body)
    assert asyncio.run(sh.script_failed(port)) is failed


def test_command_recognition_and_env():
    assert sh.is_streamlit(["C:\\x\\.venv\\Scripts\\python.exe", "-m", "streamlit", "run", "app.py"])
    assert sh.is_streamlit(["C:\\x\\Scripts\\streamlit.exe", "run", "app.py"])
    assert not sh.is_streamlit(["python", "streamlit_app.py"]) and not sh.is_streamlit(["npm", "run", "dev"])
    env = {sh.ENV_NAME: "false"}
    assert sh.enable(["python"], env) == ["python"] and env == {sh.ENV_NAME: "false"}
    assert sh.enable(["docker", "run", "img"], {}) == ["docker", "run", "-e", f"{sh.ENV_NAME}=true", "img"]


@pytest.mark.parametrize("cmd,healthy", [
    (["python", "-m", "streamlit", "run", "app.py"], False), (["python", "app.py"], True)])
def test_start_marks_the_run_and_the_health_check_uses_it(server, monkeypatch, tmp_path, cmd, healthy):
    port, answers = server
    answers["/_stcore/script-health-check"] = (503, "error")
    seen = {}
    monkeypatch.setattr(prm.subprocess, "Popen", lambda c, **k: seen.update(k["env"]) or SimpleNamespace(
        pid=1, poll=lambda: None, stdout=None))
    runner, logs, runs = prm.ProcessRunner(), [], {"r": {}}
    monkeypatch.setattr(routes, "process_runner", runner)
    monkeypatch.setattr(routes, "active_runs", runs)
    runner.start("r", cmd, tmp_path)
    assert (sh.ENV_NAME in seen) is not healthy
    assert asyncio.run(routes._health_with_port_discovery(port, "r", 5.0, logs.append)) == (healthy, port)
    assert runs["r"].get("app_error") == (None if healthy else "script_error")
