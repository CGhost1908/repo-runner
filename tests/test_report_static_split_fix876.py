"""Fix #876: rapora statik hariç / statik / kapatılmış kaynak satırları EK olarak gelir; eski satırlar aynen kalır.
Ağsız: tmp_path'te sahte results.jsonl."""
import json

from tools.trials import report

OLD_ROWS = ["Farklı repo", "Kapsam dışı (algılayıcı)", "Kapsam içi, çalıştırıldı", "Başarılı (sağlık kontrolü geçti)",
            "İnsan girdisi gereken (oranlardan çıkarıldı)", "**Başarı oranı, insansız (son durum)**",
            "**Başarı oranı, insansız (ilk deneme)**", "Başarı oranı (son durum, tümü)",
            "Başarı oranı (ilk deneme)"]


def _r(repo, fw, verdict, **kw):
    r = {"repo": repo, "source": "sample", "commit": "c1", "verdict": verdict, "final_framework": fw,
         "statuses": ["running"], "at": 1.0}
    r.update(kw)
    return r


def _fake(tmp_path):
    recs = [
        _r("o/s1", "static_html", "success"), _r("o/s2", "jekyll_docker", "success"),
        _r("o/s3", "hugo_docker", "fail", stage="start", log_tail=["x"]),
        _r("o/n1", "flask", "success"), _r("o/n2", "express", "success"), _r("o/n3", "flask", "fail", stage="install",
                                                                            log_tail=["x"]),
        _r("o/closed", "flask", "success"),
        _r("o/closed", "flask", "error", harness_note="Depo GitHub tarafindan erisime kapatilmis; urun olcumu degil"),
        _r("o/gone", None, "error", stage="detect", **{"class": "clone_failed"}),
        _r("o/invalid", "flask", "error", harness_note="Docker motoru dondu; urun sonucu degil"),
    ]
    p = tmp_path / "r.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in recs), encoding="utf-8")
    return p


def _rows(text):
    return {line.split("|")[1].strip(): line.split("|")[2].strip() for line in text.splitlines()
            if line.startswith("| ") and line.count("|") == 3}


def test_static_constant_documented():
    assert report.STATIC_FRAMEWORKS == ("static_html", "jekyll_docker", "hugo_docker")


def test_new_rows_and_old_rows_unchanged(tmp_path):
    p = _fake(tmp_path)
    recs = report.load(p)
    closed = report.closed_sources(report._read_raw(p), recs)
    new = _rows(report.render(recs, closed))
    # eski satirlar: yeni satirlar olmadan hesaplanan ayni tabloyla birebir
    for k in OLD_ROWS:
        assert k in new
    # son durum (gecerli kayitlar): s1,s2 ok; s3 fail; n1,n2,closed ok (harness_note'lu kayit gecersiz); n3 fail
    assert new["Başarılı (sağlık kontrolü geçti)"] == "5"
    assert new["Kapsam içi, çalıştırıldı"] == "7"
    assert new["**Başarı oranı, insansız (son durum)**"] == "71.4% (5/7)"
    # statik hariç: n1,n2,closed ok / n3 fail => 3/4; statik: 2/3
    assert new["Başarı oranı, insansız, statik siteler hariç (#876)"] == "75.0% (3/4)"
    assert new["Başarı oranı, insansız, yalnız statik siteler (#876)"] == "66.7% (2/3)"
    assert new["Statik site repo sayısı (#876)"] == "3"
    assert new["Statik çerçeveler (#876)"] == "static_html, jekyll_docker, hugo_docker"
    # eski satirlarin degerleri yeni ekle degismez: yeni satirlari cikar, kalan ayni
    base = [l for l in report.render(recs, closed).splitlines() if "#876" not in l]
    assert "**Başarı oranı, insansız (son durum)** | 71.4% (5/7)" in " ".join(base).replace("  ", " ")


def test_closed_sources_list(tmp_path):
    p = _fake(tmp_path)
    recs = report.load(p)
    closed = report.closed_sources(report._read_raw(p), recs)
    assert closed == ["o/closed", "o/gone"]  # harness_note kapatilmis + clone_failed; baska duzenek notu sayilmaz
    new = _rows(report.render(recs, closed))
    assert new["Kaynağı kapatılmış/silinmiş repo (oranlardan çıkarılmadı, #876)"] == "2"
    assert new["Kaynağı kapatılmış/silinmiş repolar (#876)"] == "o/closed, o/gone"
    # kapatilmis repo oranlardan sessizce cikmadi: 'o/closed' basarisi 5 icinde
    assert new["Başarılı (sağlık kontrolü geçti)"] == "5"
