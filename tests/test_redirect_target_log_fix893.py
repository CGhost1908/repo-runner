"""Fix #893: kok 3xx ise yonlendirmenin hedef kodu basarida da log'a yazilir: `[HEALTH] redirect <kok> -> <yol> -> <kod>`.

Kanit (10cw, leftovers): geoserver-cloud, reminiscence, revel-backend, pagecord, mCaptcha, best-practices-badge, reviactyl/panel, una-ui
kayitlari #803'ten sonra ama log'lari yalniz `[SUCCESS]` ile bitiyordu (tools/trials/loop.py yalniz `broken` satirlarini yaziyordu).
Olcut ayni: hedef 5xx ya da yanitsiz -> basari degil; yayimlanmamis/dis hedefe istek ATILMAZ. Ag yok: httpx.get sahte.
"""
from types import SimpleNamespace

import httpx
import pytest

from backend.services import root_verdict
from tools.trials import loop

HTML = "text/html"


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(root_verdict, "RECHECK_S", 0)


def _site(monkeypatch, pages):
    """pages: (port, yol) -> (kod, Location). Sorulan adresleri dondurur."""
    asked = []

    def get(url, **kw):
        asked.append(url)
        rest = url.split("://", 1)[1]
        hostport, _, path = rest.partition("/")
        key = (int(hostport.rsplit(":", 1)[1]), "/" + path)
        code, where = pages[key]
        headers = {"content-type": HTML, **({"location": where} if where else {})}
        return httpx.Response(code, headers=headers)

    monkeypatch.setattr(root_verdict.httpx, "get", get)
    return asked


def test_302_to_200_logs_target_and_passes(monkeypatch):
    _site(monkeypatch, {(8308, "/"): (302, "/en"), (8308, "/en"): (200, None)})
    assert root_verdict.redirect_check(8308, 302, {8308}) == (None, "[HEALTH] redirect 302 -> /en -> 200")


def test_302_to_500_fails_and_logs(monkeypatch):
    _site(monkeypatch, {(8308, "/"): (302, "/maintenance"), (8308, "/maintenance"): (500, None)})
    assert root_verdict.redirect_check(8308, 302, {8308}) == (500, "[HEALTH] redirect 302 -> /maintenance -> 500")


def test_non_redirect_root_untouched(monkeypatch):
    asked = _site(monkeypatch, {})
    for known in (200, 404, 500):
        assert root_verdict.redirect_check(8308, known, {8308}) == (None, None)
    assert asked == []


def test_other_port_published_is_asked(monkeypatch):
    asked = _site(monkeypatch, {(8308, "/"): (302, "http://localhost:8309/"), (8309, "/"): (200, None)})
    assert root_verdict.redirect_check(8308, 302, {8308, 8309}) == (None, "[HEALTH] redirect 302 -> / -> 200")
    assert any(":8309/" in u for u in asked)


@pytest.mark.parametrize("where", ["http://localhost:3000/", "http://127.0.0.1:3000/x", "https://login.example.com/a"])
def test_unpublished_or_external_not_asked(monkeypatch, where):
    asked = _site(monkeypatch, {(8308, "/"): (302, where)})
    code, line = root_verdict.redirect_check(8308, 302, {8308, 8309})
    assert code is None and line == f"[HEALTH] redirect 302 -> {where} -> hedef dış/yayımlanmamış port, sorulmadı"
    assert all(":8308/" in u for u in asked)  # hedefe hic istek yok


def test_no_answer_is_not_a_failure_and_not_logged(monkeypatch):
    def get(url, **kw):
        raise httpx.ConnectError("x")
    monkeypatch.setattr(root_verdict.httpx, "get", get)
    assert root_verdict.redirect_check(8308, 302, {8308}) == (None, None)


def test_redirect_error_unchanged_without_allowed(monkeypatch):
    _site(monkeypatch, {(8308, "/"): (302, "http://localhost:3000/"), (3000, "/"): (500, None)})
    assert root_verdict.redirect_error(8308, 302) == 500  # #803 davranisi: allowed verilmezse yerel hedef sorulur


class Client:
    def __init__(self, st):
        self.st, self.calls = st, []

    def post(self, path, **kw):
        self.calls.append(path)
        return SimpleNamespace(json=lambda: {"run_id": "x"})

    def get(self, path, **kw):
        return SimpleNamespace(json=lambda: self.st)


def _run(tmp_path, monkeypatch, st, roots, pages):
    _site(monkeypatch, pages)
    monkeypatch.setattr(loop, "LOG_DIR", tmp_path)
    monkeypatch.setattr(loop, "POLL_S", 0)
    monkeypatch.setattr(loop, "root_statuses", lambda s, p: roots)
    base = {"is_healthy": True, "status": "running", "framework": "rails", "logs": ["[SUCCESS] Application is live"]}
    trial = object.__new__(loop.Trial)
    trial.c, trial.port = Client({**base, **st}), 8308
    rec = trial._run({"repo": "a/b", "commit": "c"}, "https://github.com/a/b", {})
    return rec, (tmp_path / "a__b__c.log").read_text(encoding="utf-8").splitlines()


SINGLE = {"port": 8308, "ports": [8308], "services": [{"role": "web", "port": 8308}]}
MULTI = {"port": 8308, "ports": [8308, 8309], "services": [{"role": "backend", "port": 8308}, {"role": "frontend", "port": 8309}]}
CONTAINER = {**SINGLE, "framework": "docker", "container": True}


@pytest.mark.parametrize("st,roots,pages,verdict,expected", [
    (SINGLE, {"8308": 302}, {(8308, "/"): (302, "/en"), (8308, "/en"): (200, None)}, "success", "[HEALTH] redirect 302 -> /en -> 200"),
    (SINGLE, {"8308": 302}, {(8308, "/"): (302, "/m"), (8308, "/m"): (500, None)}, "fail", "[HEALTH] redirect 302 -> /m -> 500"),
    (CONTAINER, {"8308": 307}, {(8308, "/"): (307, "/en"), (8308, "/en"): (200, None)}, "success", "[HEALTH] redirect 307 -> /en -> 200"),
    # cok servis: arka uc (8308) sayilmaz, on yuz (8309) denetlenir
    (MULTI, {"8308": 302, "8309": 302}, {(8309, "/"): (302, "/home"), (8309, "/home"): (200, None)}, "success",
     "[HEALTH] redirect 302 -> /home -> 200"),
    (MULTI, {"8308": 200, "8309": 302}, {(8309, "/"): (302, "/home"), (8309, "/home"): (500, None)}, "fail",
     "[HEALTH] redirect 302 -> /home -> 500"),
    (SINGLE, {"8308": 302}, {(8308, "/"): (302, "http://localhost:3000/")}, "success",
     "[HEALTH] redirect 302 -> http://localhost:3000/ -> hedef dış/yayımlanmamış port, sorulmadı"),
])
def test_every_run_shape(tmp_path, monkeypatch, st, roots, pages, verdict, expected):
    rec, log = _run(tmp_path, monkeypatch, st, roots, pages)
    assert rec["verdict"] == verdict
    assert [ln for ln in log if ln.startswith("[HEALTH]")] == [expected]


@pytest.mark.parametrize("code", [200, 404])
def test_non_3xx_root_log_identical(tmp_path, monkeypatch, code):
    rec, log = _run(tmp_path, monkeypatch, SINGLE, {"8308": code}, {})
    assert rec["verdict"] == "success" and log == ["[SUCCESS] Application is live"]
