"""Fix #908: tüm kök portları 404 olan başarılar için ayrı kanıt satırları; oranlar değişmez. Ağsız, sentetik kayıt."""
import json

from tools.trials import report

OK = "Başarı, tüm kök portları 404 — bildirilen rota 2xx/3xx doğrulandı (oranlara dahil, Fix #908)"
SUS = "Başarı, tüm kök portları 404 — alternatif rota kanıtı yok/doğrulanmadı (şüpheli; oranlara dahil, Fix #908)"


def _r(repo, verdict="success", **kw):
    r = {"repo": repo, "source": "sample", "commit": "c1", "verdict": verdict, "final_framework": "flask",
         "statuses": ["running"], "at": 1.0}
    if verdict == "fail":
        r.update(stage="start", log_tail=["x"])
    r.update(kw)
    return r


def _rows(text):
    return {line.split("|")[1].strip(): line.split("|")[2].strip() for line in text.splitlines()
            if line.startswith("| ") and line.count("|") == 3}


def _last(recs):
    return {r["repo"]: r for r in recs}


def test_verified_alt_route_goes_to_verified_only():
    rows = dict(map(tuple, report.root_404_rows(_last([_r("o/a", root_status={"8301": 404},
                                                          alt_route={"8301": {"route": "/api", "status": 200}})]))))
    assert rows == {OK: 1}


def test_missing_or_bad_alt_route_is_suspicious():
    recs = [_r("o/old", root_status={"1": 404}),
            _r("o/none", root_status={"1": 404}, alt_route={"1": {"route": "/x", "status": None}}),
            _r("o/404", root_status={"1": 404}, alt_route={"1": {"route": "/x", "status": 404}}),
            _r("o/500", root_status={"1": 404}, alt_route={"1": {"route": "/x", "status": 500}})]
    assert dict(map(tuple, report.root_404_rows(_last(recs)))) == {SUS: 4}


def test_multiport_with_2xx_or_3xx_root_not_counted():
    recs = [_r("o/a", root_status={"8308": 404, "5173": 200}), _r("o/b", root_status={"8308": 404, "5173": 302})]
    assert report.root_404_rows(_last(recs)) == []


def test_failed_404_not_counted():
    assert report.root_404_rows(_last([_r("o/f", "fail", root_status={"1": 404})])) == []


def test_no_all404_success_adds_no_rows(tmp_path):
    p = tmp_path / "r.jsonl"
    p.write_text(json.dumps(_r("o/a", root_status={"1": 200})), encoding="utf-8")
    text = report.render(report.load(p), [])
    assert "Fix #908" not in text


def test_rates_identical_with_rows_present(tmp_path):
    base = [_r("o/a", root_status={"1": 200}), _r("o/b", "fail")]
    extra = base + [_r("o/c", root_status={"1": 404}, alt_route={"1": {"route": "/", "status": 204}}),
                    _r("o/d", root_status={"1": 404})]
    def rates(recs, name):
        p = tmp_path / name
        p.write_text("\n".join(json.dumps(r) for r in recs), encoding="utf-8")
        t = report.render(report.load(p), [])
        return t, _rows(t)
    t, rows = rates(extra, "e.jsonl")
    assert rows[OK] == "1" and rows[SUS] == "1"
    # o/c, o/d basarili sayildigindan oran 3/4; olcut: 404 kok basari olarak kalir (degismedi)
    assert rows["Başarı oranı (son durum, tümü)"] == "75.0%"
    assert rows["Başarılı (sağlık kontrolü geçti)"] == "3"
    # ayni kayitlarda root_status olmadan hesaplanan oranlar birebir ayni
    stripped = [{k: v for k, v in r.items() if k not in ("root_status", "alt_route")} for r in extra]
    _, rows0 = rates(stripped, "s.jsonl")
    for k, v in rows0.items():
        assert rows[k] == v
    assert OK not in rows0 and SUS not in rows0
