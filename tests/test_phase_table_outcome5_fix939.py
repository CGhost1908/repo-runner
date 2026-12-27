"""Fix #939: --closing --kanit bes sonuc baglayici (map_outcome, read_kanit, render_outcome5); ag yok, tmp_path."""
import json

import pytest

from tools.trials import phase_table
from tests.test_phase_table import rec  # noqa: F401
from tests.test_phase_table_suspect_closing_fix931 import _git, ok


@pytest.fixture(autouse=True)
def _fresh_caches():
    phase_table.reset_caches()
    yield
    phase_table.reset_caches()


@pytest.mark.parametrize("raw,want", [
    ("çalışıyor-tam", ("çalışır", "tam")),
    ("  Çalışıyor-Koşullu (önceki sınıf: ortam)", ("çalışır", "koşullu")),
    ("çalışıyor-kısmi", ("çalışır", "kısmi")),
    ("kapsam dışı", ("kapsam dışı", "")),
    ("insan girdisi", ("insan girdisi", "")),
    ("ortam", ("ortam", "")),
    ("çalıştırılamaz", ("çalıştırılamaz", "")),
    ("çalıştırılamaz (kesin; sınıf değişmedi)", ("çalıştırılamaz", "")),
])
def test_map_outcome(raw, want):
    assert phase_table.map_outcome(raw) == want


@pytest.mark.parametrize("raw", ["", "  ", "emek", "kapanış öncesi açık (sınıf: emek)", "çalışıyor-tamam", "ortamlar"])
def test_map_outcome_unmapped(raw):
    assert phase_table.map_outcome(raw) is None


def _table(rows, order=("repo", "sonuç", "son geçerli kayıt", "kanıt", "Fix")):
    t = ["# baslik", "", "| a | b |", "|---|---|", "| 1 | 2 |", "", "| " + " | ".join(order) + " |",
         "|" + "---|" * len(order)]
    for repo, res in rows:
        cell = {"repo": repo, "sonuç": res, "son geçerli kayıt": "L1", "kanıt": "x", "Fix": "#1"}
        t.append("| " + " | ".join(cell[o] for o in order) + " |")
    return "\n".join(t) + "\n\nsonra yazi\n| repo | sonuç |\n|---|---|\n| o/late | ortam |\n"


def _build(tmp_path, monkeypatch):
    base_repos = ["o/a", "o/b", "o/c", "o/d", "o/e", "o/f"]
    base = "\n".join(json.dumps(rec(r, 100 + i)) for i, r in enumerate(base_repos)) + "\n"
    monkeypatch.setattr(phase_table, "git", _git(base))
    res = tmp_path / "results.jsonl"
    res.write_text(base + json.dumps(ok("o/a", 200)) + "\n" + json.dumps(ok("o/b", 201)) + "\n"
                   + json.dumps(ok("o/c", 202)) + "\n", encoding="utf-8")
    q, lo = tmp_path / "queue.txt", tmp_path / "leftovers.md"
    q.write_text("", encoding="utf-8")
    lo.write_text("", encoding="utf-8")
    return phase_table.build(res, q, lo, "BASE", "BASE^")


def test_outcome5_section(tmp_path, monkeypatch):
    d = _build(tmp_path, monkeypatch)
    kp = tmp_path / "kanit.md"
    # sutun sirasi karisik: baslik adlarina gore okunur
    kp.write_text(_table([("o/A", "çalışıyor-tam"), ("o/b", "ortam"), ("o/c", "çalışıyor-kısmi"),
                          ("o/d", "çalıştırılamaz (kesin)"), ("o/e", "emek"), ("o/zzz", "kapsam dışı")],
                         order=("Fix", "kanıt", "sonuç", "repo", "son geçerli kayıt")), encoding="utf-8")
    kanit = phase_table.read_kanit(kp)
    assert "o/late" not in kanit and kanit["o/a"] == "çalışıyor-tam"
    out = phase_table.render_closing(d, "BASE", "BASE^", kanit)
    sec = out[out.index("## Beşli sonuç (Fix #939)"):]
    assert "| çalışır | 2 |" in sec and "| ortam | 1 |" in sec and "| çalıştırılamaz | 1 |" in sec
    assert "| kapsam dışı | 0 |" in sec and "| insan girdisi | 0 |" in sec
    assert "kısmi 1, tam 1" in sec
    # sonuçsuz: 'emek' (ham değerle) ve tabloda olmayan o/f
    un = sec[sec.index("### sonuçsuz"):sec.index("### çelişki")]
    assert "- o/e (ham: 'emek')" in un and "- o/f (kanıtta yok)" in un and "o/d" not in un
    # çelişki: o/b çözüldü ama kanıt ortam; o/d kanıt çalışır değil ve çözüldü değil -> yok
    co = sec[sec.index("### çelişki"):sec.index("### kanıtta olup")]
    assert "o/b: phase_table çözüldü, kanıt 'ortam'" in co and "o/a" not in co and "o/c" not in co
    assert "- o/zzz" in sec[sec.index("### kanıtta olup"):]
    # sinif degismez
    assert [r["closing"] for r in d["rows"]] == [r["closing"] for r in _build(tmp_path, monkeypatch)["rows"]]


def test_contradiction_proof_not_success(tmp_path, monkeypatch):
    d = _build(tmp_path, monkeypatch)
    kp = tmp_path / "kanit.md"
    kp.write_text(_table([("o/d", "çalışıyor-tam")]), encoding="utf-8")
    out = phase_table.render_closing(d, "BASE", "BASE^", phase_table.read_kanit(kp))
    assert "o/d: kanıt çalışır, son geçerli kayıt" in out and "(başarı değil)" in out


def test_without_flag_identical(tmp_path, monkeypatch):
    d = _build(tmp_path, monkeypatch)
    plain = phase_table.render_closing(d, "BASE", "BASE^")
    assert "Beşli sonuç" not in plain
    kp = tmp_path / "kanit.md"
    kp.write_text(_table([("o/a", "çalışıyor-tam")]), encoding="utf-8")
    withk = phase_table.render_closing(d, "BASE", "BASE^", phase_table.read_kanit(kp))
    assert withk.startswith(plain.rstrip("\n"))
    assert phase_table.render_closing(d, "BASE", "BASE^", None) == plain


def test_missing_table_raises(tmp_path):
    kp = tmp_path / "k.md"
    kp.write_text("yok\n", encoding="utf-8")
    with pytest.raises(ValueError):
        phase_table.read_kanit(kp)
