"""Fix #213: rapor ham hata sinifini zaman asimi yuzunden ezmez; sure asimi timeout_reason ile ayri gorunur,
basari sayisi ve insansiz oran degismez."""
import json

from tools.trials import loop, report
from tools.trials.classify import superclass


def _rec(repo, cls_log, *, stage="health", timed_out=True, reason=None, verdict="fail"):
    r = {"repo": repo, "source": "sample", "commit": "c1", "verdict": verdict, "stage": stage,
         "statuses": ["running"], "timed_out": timed_out, "log_tail": cls_log, "at": 1.0}
    if reason:
        r["timeout_reason"] = reason
    return r


# ham sinif ciktilari: listens_elsewhere (start alt sinifi), build_failed, db_unreachable (insan girdisi)
LISTENS = ["Error: listen EADDRINUSE", "[PORT] App ignored requested port :8000 and is listening on :9999"]


def _raw(lines, stage):
    from tools.trials.classify import classify_log
    return classify_log(lines, stage)


def test_failure_class_keeps_raw_class():
    assert loop.failure_class(["nothing"], "install", True) == _raw(["nothing"], "install") == "install_other"
    assert loop.failure_class(["nothing"], "health", True) == "no_health_response"
    assert not loop.failure_class(["x"], "health", True).startswith("timeout_")


def test_load_keeps_raw_class_and_timeout_fields(tmp_path):
    lines = ["[ERROR] Application process exited unexpectedly", "error: could not compile `app`", "Compiling x"]
    recs = [_rec("a/build", lines, stage="start", reason="silent"),
            _rec("a/quiet", ["--> Performing port health check..."], reason="cap"),
            _rec("a/old", ["--> Performing port health check..."])]
    p = tmp_path / "r.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in recs), encoding="utf-8")
    out = {r["repo"]: r for r in report.load(p)}
    for r in out.values():
        assert not r["class"].startswith("timeout_")
        assert r["timed_out"] is True
    assert out["a/quiet"]["class"] == "no_health_response" and out["a/quiet"]["timeout_reason"] == "cap"
    assert "timeout_reason" not in out["a/old"]


def test_report_shows_both_raw_class_and_timeout_reason():
    recs = [_rec("a/quiet", ["--> Performing port health check..."], reason="silent"),
            _rec("a/old", ["--> Performing port health check..."])]
    recs[0]["class"] = recs[1]["class"] = "no_health_response"
    text = report.render(recs)
    assert "| no_health_response | 2 |" in text and "silent:1, yok (eski kayıt):1" in text
    assert "| timeout_reason | Repo | Ham sınıflar (Fix #213) |" in text
    assert "| silent | 1 | no_health_response:1 |" in text
    assert "timeout_health" not in text


def test_counts_and_unattended_rate_unchanged():
    """db_unreachable normalde insan girdisidir; ama zaman asimli kosuda eskiden arac_siniri sayilirdi (timeout_health).
    Sinif ham kalsa da oran ayni kalmali."""
    db_log = ["Connection refused: could not connect to server: connection to server at localhost port 5432 failed"]
    assert superclass(_raw(db_log, "health")) == "insan_girdisi"          # ham sinif insan girdisi...
    recs = [_rec("a/ok", [], verdict="success", timed_out=False, stage=None),
            _rec("a/timeout-db", db_log, timed_out=True, reason="cap"),   # ...ama zaman asimli: eski sayim arac
            _rec("a/real-db", db_log, stage="start", timed_out=False)]    # zaman asimsiz: insan girdisi
    for r in recs[1:]:
        r["class"] = _raw(db_log, r["stage"])
    text = report.render(recs)
    assert "İnsan girdisi gereken (oranlardan çıkarıldı) | 1 |" in text
    assert "50.0% (1/2)" in text                                           # 1 basari / (3 - 1 insan)
    assert loop.counted_superclass(recs[1]) == "arac_siniri"
    assert loop.counted_superclass(recs[2]) == "insan_girdisi"


def test_real_results_before_after_same_headline(tmp_path):
    """Eski kuralla (timed_out -> timeout_<asama>) ve yeni kuralla uretilen basari/insansiz oran satirlari ayni."""
    from tools.trials.classify import START_SUBCLASSES, classify_log
    path = report.DATA / "results.jsonl"
    if not path.exists():
        return
    new = report.load(path)
    old = report.load(path)
    for r in old:
        if r.get("verdict") == "fail" and r.get("log_tail") is not None and r.get("timed_out"):
            if r["class"] in ("install_other", "no_health_response", *START_SUBCLASSES):
                r["class"] = f"timeout_{r.get('stage')}"
    keep = ("Başarılı (sağlık", "İnsan girdisi gereken", "Başarı oranı", "Kapsam içi")
    pick = lambda t: [ln for ln in t.splitlines() if ln.startswith("| ") and any(k in ln for k in keep)]
    ro = pick(report.render(old))
    # eski kayitlarda superclass(timeout_<asama>) kullanilir: counted_superclass ham sinifta ayni sonucu verir
    assert ro == pick(report.render(new))
