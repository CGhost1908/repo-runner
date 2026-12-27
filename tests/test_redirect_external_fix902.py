"""Fix #902: kok 3xx dis host ya da yayimlanmamis porta gidiyorsa kayda `redirect_external=host:port` yazilir.

Kanit (10db, leftovers): reviactyl/panel (302 -> http://panel.example.com), lylo/pagecord (302 -> http://localhost:3000, kosu 8308).
Yalniz kanit alani: basari olcutu, eski kayitlar ve oranlar ayni. Ag yok: httpx.get sahte.
"""
import httpx
import pytest

from backend.services import root_verdict
from tools.trials import loop, report


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(root_verdict, "RECHECK_S", 0)


def _site(monkeypatch, pages):
    def get(url, **kw):
        rest = url.split("://", 1)[1]
        hostport, _, path = rest.partition("/")
        code, where = pages[(int(hostport.rsplit(":", 1)[1]), "/" + path)]
        return httpx.Response(code, headers={"content-type": "text/html", **({"location": where} if where else {})})
    monkeypatch.setattr(root_verdict.httpx, "get", get)


def _proof(monkeypatch, pages, known=302, allowed=frozenset({8308})):
    _site(monkeypatch, pages)
    return root_verdict.redirect_check(8308, known, set(allowed))


@pytest.mark.parametrize("where,expected", [
    ("http://panel.example.com/auth/login", "panel.example.com:80"),
    ("http://localhost:3000/", "localhost:3000"),
    ("https://idp.example.org/authorize?x=1", "idp.example.org:443"),
])
def test_external_target_gets_field_and_verdict_is_unchanged(monkeypatch, where, expected):
    code, line = _proof(monkeypatch, {(8308, "/"): (302, where)})
    assert code is None  # karar: basari kalir (olcut gevsetilmedi, sikilastirilmadi)
    assert loop.redirect_external([line]) == expected


def test_same_port_target_has_no_field(monkeypatch):
    code, line = _proof(monkeypatch, {(8308, "/"): (302, "/en"), (8308, "/en"): (200, None)})
    assert (code, line) == (None, "[HEALTH] redirect 302 -> /en -> 200")
    assert loop.redirect_external([line]) is None


def test_non_redirect_root_has_no_field(monkeypatch):
    for known in (200, 404, 500):
        code, line = _proof(monkeypatch, {}, known=known)
        assert (code, line) == (None, None)
        assert loop.redirect_external([line] if line else []) is None
    assert loop.redirect_external([]) is None


def test_several_targets_deduplicated_and_other_lines_ignored():
    lines = ["[HEALTH] redirect 302 -> http://localhost:3000/ -> hedef dış/yayımlanmamış port, sorulmadı",
             "[HEALTH] redirect 302 -> http://localhost:3000/x -> hedef dış/yayımlanmamış port, sorulmadı",
             "[HEALTH] redirect 302 -> /en -> 200", "[HEALTH] root 404 -> /docs -> 200"]
    assert loop.redirect_external(lines) == "localhost:3000"


def test_report_counts_field_in_separate_row_only():
    ok = {"verdict": "success"}
    assert report.redirect_external_rows({"a": ok, "b": ok}) == []  # eski kayitlar: satir yok
    rows = report.redirect_external_rows({"a": ok, "b": {**ok, "redirect_external": "localhost:3000"},
                                          "c": {"verdict": "fail", "redirect_external": "x:80"}})
    assert len(rows) == 1 and rows[0][1] == 1
