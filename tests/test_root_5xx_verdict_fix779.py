"""Fix #779: arayuz/web servisinin koku kalici 5xx ise kosu basari sayilmaz (urun karari ve deneme dongusu ayni olcut).

Kanit: Deali-Axy/StarBlog cd4ffcc, root_status {'8308': 404, '8309': 500}; API acik, web 500, karar "success" yazilmisti.
"""
import asyncio
from types import SimpleNamespace

import pytest

from backend.models import ServiceConfig, StatusEnum
from backend.services import root_verdict
from tests.test_multi_service_rule_retry_fix600 import Runner, _run
from tools.trials import loop

HTML, JSON = "text/html; charset=utf-8", "application/json"


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(root_verdict, "RECHECK_S", 0)


def _answers(monkeypatch, *answers):
    left, asked = list(answers), []

    def ask(port):
        asked.append(port)
        return left.pop(0) if len(left) > 1 else left[0]

    monkeypatch.setattr(root_verdict, "ask", ask)
    return asked


@pytest.mark.parametrize("answers,expected", [
    ([(500, HTML)], 500),
    ([(503, "")], 503),
    ([(500, HTML), (200, HTML)], None),   # isinma: sonra acildi
    ([(500, HTML), (404, HTML)], None),
    ([(500, JSON)], None),                # kokunde bilerek 5xx veren API
    ([(503, "application/problem+json")], None),
    ([None], 500),                        # yanit gecikti: bilinen 5xx gecerli kalir
])
def test_only_a_lasting_page_error_counts(monkeypatch, answers, expected):
    _answers(monkeypatch, *answers)
    assert root_verdict.lasting_error(8309, 500) == expected


class Web(Runner):
    """Arka uc saglikli; arayuzun koku `status` donuyor."""

    def __init__(self, status):
        super().__init__([], [])
        self.status = status

    def start(self, key, cmd, cwd, log_cb=None, extra_env=None):
        proc = super().start(key, cmd, cwd, log_cb, extra_env)
        if key == "r:frontend":
            self.live[key] = False
        return proc

    def server_error(self, key):
        return 500 if key == "r:frontend" and self.status == 500 else None

    def last_status(self, key):
        return self.status if key == "r:frontend" else 200


@pytest.fixture
def quick(monkeypatch):
    from backend.api import routes
    monkeypatch.setattr(routes.late_health, "LATE_HEALTH_S", 0.05)
    monkeypatch.setattr(routes.late_health, "POLL_S", 0)
    monkeypatch.setattr(routes, "_health_timeout", lambda fw: 0)


@pytest.mark.parametrize("status", [500, 503])
def test_live_api_does_not_hide_a_broken_web_service(tmp_path, monkeypatch, quick, status):
    asked = _answers(monkeypatch, (status, HTML))
    run, _ = _run(tmp_path, monkeypatch, Web(status))
    assert run["is_healthy"] is False and run["status"] == StatusEnum.FAILED and set(asked) == {5173}
    assert any(f"HTTP {status}" in ln and "#779" in ln for ln in run["logs"])


@pytest.mark.parametrize("answer", [(200, HTML), (500, JSON)])
def test_recovered_page_or_api_keeps_todays_verdict(tmp_path, monkeypatch, quick, answer):
    _answers(monkeypatch, answer)
    run, _ = _run(tmp_path, monkeypatch, Web(500))
    assert run["is_healthy"] is True


def test_service_without_http_answer_is_not_judged_here(tmp_path, monkeypatch, quick):
    assert _answers(monkeypatch, None) == []
    run, _ = _run(tmp_path, monkeypatch, Web(None))
    assert run["is_healthy"] is True


def test_backend_role_is_left_to_fix323():
    svcs = [(ServiceConfig(role="backend", port=1), False, "a"), (ServiceConfig(role="worker", port=2), False, "b"),
            (ServiceConfig(role="frontend", port=3), True, "c")]
    assert [s.port for s, _ in root_verdict.suspects(svcs, lambda key: 500)] == [2]


# --- deneme dongusu ---

STARBLOG = {"port": 8308, "ports": [8308, 8309], "services": [
    {"role": "frontend", "port": 8308, "name": "Api"}, {"role": "worker", "port": 8309, "name": "Web"}]}


@pytest.mark.parametrize("st,roots,ports", [
    (STARBLOG, {"8308": 404, "8309": 500}, [8309]),
    (STARBLOG, {"8308": 404, "8309": 200}, []),
    ({"port": 8301, "services": [{"role": "backend", "port": 8301}]}, {"8301": 500}, []),       # tek servis: #131/#138
    (STARBLOG, {"8308": 404, "8309": None}, []),
    ({**STARBLOG, "open_path": "/scout"}, {"8308": 500, "8309": 200, "8308/scout": 200}, []),               # belgedeki sayfa acik
    ({"port": 8308, "services": [{"role": "backend", "port": 8308}, {"role": "frontend", "port": 5173}]},
     {"8308": 500, "5173": 200}, []),                                                               # arka uc koku: #323
])
def test_loop_suspects(st, roots, ports):
    assert loop.failing_roots(st, roots) == {p: 500 for p in ports}


class Client:
    def __init__(self, st):
        self.st, self.calls = st, []

    def post(self, path, **kw):
        self.calls.append(path)
        return SimpleNamespace(json=lambda: {"run_id": "x"})

    def get(self, path, **kw):
        return SimpleNamespace(json=lambda: self.st)


@pytest.mark.parametrize("answer,verdict", [((500, HTML), "fail"), ((200, HTML), "success"), ((500, JSON), "success")])
def test_loop_verdict(tmp_path, monkeypatch, answer, verdict):
    _answers(monkeypatch, answer)
    monkeypatch.setattr(loop, "LOG_DIR", tmp_path)
    monkeypatch.setattr(loop, "POLL_S", 0)
    monkeypatch.setattr(loop, "root_statuses", lambda st, port: {"8308": 404, "8309": 500})
    st = {**STARBLOG, "is_healthy": True, "status": "running", "framework": "dotnet",
          "logs": ["SQLite Error 1: 'no such table: visit_record'."]}
    trial = object.__new__(loop.Trial)
    trial.c, trial.port = Client(st), 8308
    rec = trial._run({"repo": "a/b", "commit": "c"}, "https://github.com/a/b", {})
    assert rec["verdict"] == verdict and rec["root_status"] == {"8308": 404, "8309": 500}
    assert trial.c.calls[-1] == "/stop/x"
    assert ("HTTP 500" in "".join(rec.get("log_tail", []))) == (verdict == "fail")


def test_ask_reports_status_and_type():
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(500)
            self.send_header("Content-Type", self.headers["Accept"].split(",")[0])
            self.end_headers()

        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert root_verdict.ask(srv.server_port) == (500, "text/html")
    finally:
        srv.shutdown()
        srv.server_close()
    assert root_verdict.ask(1) is None
