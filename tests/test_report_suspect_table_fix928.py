"""Fix #928: supheli basarilar (#902/#908/#926) tek kanit tablosunda; oranlar degismez. Agsiz, sentetik."""
import json

from tools.trials import report

HEAD = "## Şüpheli başarılar (oranlara dahil, Fix #928)"


def _r(repo, verdict="success", **kw):
    r = {"repo": repo, "source": "sample", "commit": "c1", "verdict": verdict, "final_framework": "flask",
         "statuses": ["running"], "at": 1.0}
    if verdict == "fail":
        r.update(stage="start", log_tail=["x"], **{"class": "start_unknown"})
    r.update(kw)
    return r


def _last(recs):
    return {r["repo"]: r for r in recs}


def _render(recs, tmp_path, **kw):
    p = tmp_path / "r.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in recs), encoding="utf-8")
    return report.render(report.load(p), [], **kw)


def test_each_reason_alone():
    rows = report.suspect_success_rows(_last([
        _r("o/redir", redirect_external="https://x.io/", root_status={"3000": 302}, run_s=10.0),
        _r("o/r404", root_status={"3000": 404}, run_s=10.0),
        _r("o/slow", root_status={"3000": 200}, run_s=900.1),
    ]))
    by = {r[0]: r for r in rows}
    assert by["o/redir"][1] == "redirect_external"
    assert by["o/r404"][1] == "root_404_unverified"
    assert by["o/slow"][1] == ">900s"
    assert by["o/slow"][2] == "900.1"
    assert "root_status=" in by["o/r404"][3] and "redirect_external=https://x.io/" in by["o/redir"][3]


def test_combined_reasons_deterministic():
    rows = report.suspect_success_rows(_last([
        _r("o/all", redirect_external="https://x.io/", root_status={"1": 404}, run_s=1000.0)]))
    assert rows[0][1] == "redirect_external, root_404_unverified, >900s"


def test_normal_and_verified_404_excluded():
    rows = report.suspect_success_rows(_last([
        _r("o/ok", root_status={"3000": 200}, run_s=900.0),
        _r("o/alt", root_status={"3000": 404}, alt_route={"3000": {"path": "/docs", "status": 200}}, run_s=5.0),
    ]))
    assert rows == []


def test_alt_route_unverified_still_suspect_and_shown():
    rows = report.suspect_success_rows(_last([
        _r("o/a", root_status={"3000": 404}, alt_route={"3000": {"path": "/x", "status": 404}})]))
    assert rows[0][1] == "root_404_unverified" and "alt_route=" in rows[0][3]


def test_fail_excluded():
    assert report.suspect_success_rows(_last([
        _r("o/f", "fail", redirect_external="https://x.io/", root_status={"1": 404}, run_s=2000.0)])) == []


def test_phase_summary_from_log_path_and_missing(tmp_path):
    log = tmp_path / "a.log"
    log.write_text("[PHASE] install start t=+0.0\n[PHASE] install end t=+12.5\n[PHASE] health start t=+13.0\n",
                   encoding="utf-8")
    rows = report.suspect_success_rows(_last([
        _r("o/a", run_s=1000.0, log_path=str(log)),
        _r("o/b", run_s=1000.0, log_path=str(tmp_path / "yok.log")),
        _r("o/c", run_s=1000.0),
    ]), log_dir=tmp_path)
    by = {r[0]: r[4] for r in rows}
    assert "install 12.5 sn" in by["o/a"] and "health 0.0 sn (açık x1)" in by["o/a"]
    assert by["o/b"] == "-" and by["o/c"] == "-"


def test_old_log_without_markers(tmp_path):
    log = tmp_path / "old.log"
    log.write_text("no markers here\n", encoding="utf-8")
    rows = report.suspect_success_rows(_last([_r("o/a", run_s=1000.0, log_path=str(log))]))
    assert rows[0][4] == "-"


def test_section_absent_without_suspects_and_rates_unchanged(tmp_path):
    clean = [_r("o/a", root_status={"1": 200}, run_s=5.0), _r("o/f", "fail")]
    assert HEAD not in _render(clean, tmp_path)
    sus = clean + [_r("o/s", root_status={"1": 404}, run_s=5.0)]
    out = _render(sus, tmp_path)
    assert HEAD in out and "| o/s | root_404_unverified | 5.0 |" in out

    def rates(t):
        return [ln for ln in t.splitlines() if "Başarı oranı" in ln]
    base = _render([_r("o/a", root_status={"1": 200}, run_s=5.0), _r("o/f", "fail"),
                    _r("o/s", root_status={"1": 200}, run_s=5.0)], tmp_path)
    # ayni verdict dagilimi: supheli olmak oran satirlarini degistirmez
    assert rates(out) == rates(base)
