"""Fix #941: --closing --kanit 'eski kanit' listesi (kanit satiri < guncel satir); ag yok, tmp_path."""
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


def _build(tmp_path, monkeypatch):
    repos = ["o/a", "o/b", "o/c", "o/d"]
    base = "\n".join(json.dumps(rec(r, 100 + i)) for i, r in enumerate(repos)) + "\n"  # satir 1-4
    monkeypatch.setattr(phase_table, "git", _git(base))
    res = tmp_path / "results.jsonl"
    # o/a -> satir 5, o/b -> 6, o/c -> 7 (bozuk satir 8 ve harness_note'lu satir 9 sayilmaz), o/d son kayit: satir 4
    extra = [json.dumps(ok("o/a", 200)), json.dumps(ok("o/b", 201)), json.dumps(ok("o/c", 202)),
             "{bozuk", json.dumps({**ok("o/c", 203), "harness_note": "duzenek"})]
    res.write_text(base + "\n".join(extra) + "\n", encoding="utf-8")
    q, lo = tmp_path / "queue.txt", tmp_path / "leftovers.md"
    q.write_text("", encoding="utf-8")
    lo.write_text("", encoding="utf-8")
    return phase_table.build(res, q, lo, "BASE", "BASE^")


def _kanit(tmp_path, cells):
    kp = tmp_path / "kanit.md"
    t = ["| repo | sonuç | son geçerli kayıt | kanıt |", "|---|---|---|---|"]
    t += [f"| {r} | çalışıyor-tam | {c} | x |" for r, c in cells]
    kp.write_text("\n".join(t) + "\n", encoding="utf-8")
    return kp


def _stale(out):
    sec = out[out.index("### eski kanıt"):]
    return sec


def test_now_line_ignores_invalid(tmp_path, monkeypatch):
    d = _build(tmp_path, monkeypatch)
    assert {r["key"]: r["now_line"] for r in d["rows"]} == {"o/a": 5, "o/b": 6, "o/c": 7, "o/d": 4}


def test_older_evidence_listed(tmp_path, monkeypatch):
    d = _build(tmp_path, monkeypatch)
    kp = _kanit(tmp_path, [("o/a", "L2, abc, 1 sn"), ("o/b", "satır 3, abc")])
    out = phase_table.render_closing(d, "BASE", "BASE^", phase_table.read_kanit(kp), phase_table.read_kanit_records(kp))
    sec = _stale(out)
    assert "### eski kanıt (2;" in sec
    assert "- o/a: kanıt satırı L2, güncel satır L5" in sec and "- o/b: kanıt satırı L3, güncel satır L6" in sec


def test_equal_or_newer_not_listed(tmp_path, monkeypatch):
    d = _build(tmp_path, monkeypatch)
    kp = _kanit(tmp_path, [("o/a", "L5, abc"), ("o/b", "L99, abc"), ("o/c", "L7")])
    out = phase_table.render_closing(d, "BASE", "BASE^", phase_table.read_kanit(kp), phase_table.read_kanit_records(kp))
    assert "### eski kanıt (0;" in _stale(out) and "- yok" in _stale(out)


def test_cell_without_number_skipped(tmp_path, monkeypatch):
    d = _build(tmp_path, monkeypatch)
    kp = _kanit(tmp_path, [("o/a", "çalıştırılmadı"), ("o/b", ""), ("o/c", "L-, 12 sn"), ("o/d", "Lx1")])
    out = phase_table.render_closing(d, "BASE", "BASE^", phase_table.read_kanit(kp), phase_table.read_kanit_records(kp))
    assert "### eski kanıt (0;" in _stale(out)
    assert phase_table.evidence_line("L12, abc") == 12 and phase_table.evidence_line("yok") is None


def test_missing_record_column_safe(tmp_path, monkeypatch):
    d = _build(tmp_path, monkeypatch)
    kp = tmp_path / "k.md"
    kp.write_text("| repo | sonuç |\n|---|---|\n| o/a | ortam |\n", encoding="utf-8")
    assert phase_table.read_kanit_records(kp) == {}
    out = phase_table.render_closing(d, "BASE", "BASE^", phase_table.read_kanit(kp), phase_table.read_kanit_records(kp))
    assert "### eski kanıt (0;" in out


def test_counts_and_classes_unchanged_and_plain_identical(tmp_path, monkeypatch):
    d = _build(tmp_path, monkeypatch)
    kp = _kanit(tmp_path, [("o/a", "L2"), ("o/b", "L3")])
    kanit = phase_table.read_kanit(kp)
    plain = phase_table.render_closing(d, "BASE", "BASE^")
    assert "eski kanıt" not in plain
    old = phase_table.render_closing(d, "BASE", "BASE^", kanit)  # #939 cikti (kanit_rec yok)
    new = phase_table.render_closing(d, "BASE", "BASE^", kanit, phase_table.read_kanit_records(kp))
    assert new.startswith(old.rstrip("\n")) and "eski kanıt" not in old
    assert phase_table.render_closing(d, "BASE", "BASE^", None) == plain
