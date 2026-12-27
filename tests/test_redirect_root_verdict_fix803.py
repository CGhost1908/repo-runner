"""Fix #803: kok 3xx ise yonlendirmenin vardigi sayfa kalici 5xx ise kosu basari sayilmaz (yalniz sikilastirir).

Kanit: DFE-Digital/early-years-foundation-recovery cbbe641 (kayit 1826), root_status {8308: 302}; `/` 302 -> `/maintenance` -> 500
(`cbbe641.log:956-990`), saglik denetimi 302'yi ayakta sayip "success" yazdi. Basarili biçim: yshmarov/moneygun cbbe641 (kok 302 -> `/session/new`, `moneygun.log:866`; sayfa 200 donen giris sayfasi olarak modellenir, gunlukte `/session/new` istegi yok).
Ag yok: httpx.get sahte, bekleme sifir.
"""
from types import SimpleNamespace

import httpx
import pytest

from backend.services import root_verdict
from tools.trials import loop

HTML, JSON = "text/html; charset=utf-8", "application/json"


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(root_verdict, "RECHECK_S", 0)


def _site(monkeypatch, pages):
    """pages: yol -> (kod, icerik turu, Location). Istenen adresleri `asked` listesine yazar."""
    asked = []

    def get(url, **kw):
        assert kw["follow_redirects"] is False
        asked.append(url)
        path = "/" + url.split("/", 3)[3] if url.count("/") > 2 else "/"
        code, kind, where = pages[path]
        headers = {"content-type": kind}
        if where:
            headers["location"] = where
        return httpx.Response(code, headers=headers)

    monkeypatch.setattr(root_verdict.httpx, "get", get)
    return asked


@pytest.mark.parametrize("pages,expected", [
    # early-years: `/` 302 -> `/maintenance` 500 (kalici)
    ({"/": (302, HTML, "http://127.0.0.1:8308/maintenance"), "/maintenance": (500, HTML, None)}, 500),
    ({"/": (302, HTML, "/maintenance"), "/maintenance": (503, "", None)}, 503),                       # goreli Location
    ({"/": (302, HTML, "/a"), "/a": (301, HTML, "/b"), "/b": (500, HTML, None)}, 500),               # zincir
    # moneygun: kok 302 -> /session/new (giris sayfasi 200): karar degismez
    ({"/": (302, HTML, "/session/new"), "/session/new": (200, HTML, None)}, None),
    ({"/": (302, HTML, "/gone"), "/gone": (404, HTML, None)}, None),                                  # 4xx ayakta sayilir (#779)
    ({"/": (302, HTML, "/api"), "/api": (500, JSON, None)}, None),                                    # bilerek JSON 5xx
    ({"/": (302, HTML, "https://login.example.com/x")}, None),                                        # baska konak: karar yok
    ({"/": (302, HTML, "/")}, None),                                                                  # dongu: karar yok
])
def test_redirect_target_decides(monkeypatch, pages, expected):
    _site(monkeypatch, pages)
    assert root_verdict.redirect_error(8308, 302) == expected


def test_a_page_that_warms_up_is_not_an_error(monkeypatch):
    left = [(500, HTML), (200, HTML)]
    monkeypatch.setattr(root_verdict, "follow", lambda port: left.pop(0) if len(left) > 1 else left[0])
    assert root_verdict.redirect_error(8308, 302) is None


@pytest.mark.parametrize("known", [200, 404, 500, 101])
def test_only_a_3xx_root_is_followed(monkeypatch, known):
    monkeypatch.setattr(root_verdict, "follow", lambda port: pytest.fail("yalniz 3xx kok izlenir"))
    assert root_verdict.redirect_error(8308, known) is None


def test_no_answer_keeps_the_verdict(monkeypatch):
    def get(url, **kw):
        raise httpx.ConnectError("kapali")

    monkeypatch.setattr(root_verdict.httpx, "get", get)
    assert root_verdict.follow(8308) is None
    assert root_verdict.redirect_error(8308, 302) is None


SINGLE = {"port": 8308, "services": [{"role": "frontend", "port": 8308}]}
MULTI = {"port": 8308, "ports": [8308, 8309], "services": [
    {"role": "backend", "port": 8308}, {"role": "frontend", "port": 8309}]}


@pytest.mark.parametrize("st,roots,ports", [
    (SINGLE, {"8308": 302}, [8308]),                 # early-years: tek servis
    (SINGLE, {"8308": 200}, []),
    (SINGLE, {"8308": 500}, []),                     # 5xx kok #779/#131'in konusu
    (SINGLE, {"8308": None}, []),
    (MULTI, {"8308": 302, "8309": 302}, [8309]),     # arka uc rolu sayilmaz (#323)
    ({**SINGLE, "open_path": "/scout"}, {"8308": 302, "8308/scout": 200}, []),
])
def test_loop_candidates(st, roots, ports):
    assert sorted(loop.failing_redirects(st, roots)) == ports


class Client:
    def __init__(self, st):
        self.st, self.calls = st, []

    def post(self, path, **kw):
        self.calls.append(path)
        return SimpleNamespace(json=lambda: {"run_id": "x"})

    def get(self, path, **kw):
        return SimpleNamespace(json=lambda: self.st)


@pytest.mark.parametrize("target,verdict", [((500, HTML), "fail"), ((200, HTML), "success"), ((404, HTML), "success"),
                                            (None, "success")])
def test_loop_verdict(tmp_path, monkeypatch, target, verdict):
    monkeypatch.setattr(root_verdict, "follow", lambda port, *a, **k: target)  # Fix #893: allowed/trace da gecer
    monkeypatch.setattr(loop, "LOG_DIR", tmp_path)
    monkeypatch.setattr(loop, "POLL_S", 0)
    monkeypatch.setattr(loop, "root_statuses", lambda st, port: {"8308": 302})
    st = {**SINGLE, "is_healthy": True, "status": "running", "framework": "rails", "logs": ["[SUCCESS] Application is live"]}
    trial = object.__new__(loop.Trial)
    trial.c, trial.port = Client(st), 8308
    rec = trial._run({"repo": "a/b", "commit": "c"}, "https://github.com/a/b", {})
    assert rec["verdict"] == verdict and rec["root_status"] == {"8308": 302}
    assert trial.c.calls[-1] == "/stop/x"
    assert ("HTTP 500" in "".join(rec.get("log_tail", []))) == (verdict == "fail")
    if verdict == "fail":
        assert rec["class"] == "server_error_5xx"
