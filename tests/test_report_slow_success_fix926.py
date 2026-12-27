"""Fix #926: >CONTAINER_HEALTH_TIMEOUT_S (900 sn) suren basarilar icin ayri kanit satiri; oranlar degismez. Agsiz, sentetik."""
import json

from backend.api.routes import CONTAINER_HEALTH_TIMEOUT_S
from tools.trials import report

LABEL = "Başarı, >900 sn süren (şüpheli; oranlara dahil, Fix #926)"


def _r(repo, verdict="success", **kw):
    r = {"repo": repo, "source": "sample", "commit": "c1", "verdict": verdict, "final_framework": "flask",
         "statuses": ["running"], "at": 1.0}
    if verdict == "fail":
        r.update(stage="start", log_tail=["x"])
    r.update(kw)
    return r


def _last(recs):
    return {r["repo"]: r for r in recs}


def _rows(text):
    return {line.split("|")[1].strip(): line.split("|")[2].strip() for line in text.splitlines()
            if line.startswith("| ") and line.count("|") == 3}


def _render(recs, tmp_path, name):
    p = tmp_path / name
    p.write_text("\n".join(json.dumps(r) for r in recs), encoding="utf-8")
    return report.render(report.load(p), [])


def test_limit_is_single_source():
    assert CONTAINER_HEALTH_TIMEOUT_S == 900.0
    assert report.CONTAINER_HEALTH_TIMEOUT_S is CONTAINER_HEALTH_TIMEOUT_S


def test_boundary_900_not_counted_900_1_counted():
    assert report.slow_success_rows(_last([_r("o/a", run_s=900.0)])) == []
    assert report.slow_success_rows(_last([_r("o/a", run_s=900.1)])) == [[LABEL, 1]]


def test_failed_run_not_counted():
    assert report.slow_success_rows(_last([_r("o/f", "fail", run_s=1500.0)])) == []


def test_missing_or_none_run_s_safe():
    recs = [_r("o/a"), _r("o/b", run_s=None), _r("o/c", run_s="x"), _r("o/d", run_s=True)]
    assert report.slow_success_rows(_last(recs)) == []


def test_no_slow_success_adds_no_row(tmp_path):
    assert "Fix #926" not in _render([_r("o/a", run_s=300.0)], tmp_path, "n.jsonl")


def test_rates_identical_with_row_present(tmp_path):
    base = [_r("o/a", run_s=100.0), _r("o/b", "fail", run_s=1500.0)]
    extra = base + [_r("o/c", run_s=1200.0), _r("o/d", run_s=900.1)]
    rows = _rows(_render(extra, tmp_path, "e.jsonl"))
    assert rows[LABEL] == "2"
    stripped = [{k: v for k, v in r.items() if k != "run_s"} for r in extra]
    rows0 = _rows(_render(stripped, tmp_path, "s.jsonl"))
    assert LABEL not in rows0
    for k, v in rows0.items():
        if k != "Medyan çalıştırma süresi (sn)":
            assert rows[k] == v, k
