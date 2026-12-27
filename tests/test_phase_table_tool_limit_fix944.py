"""Fix #944: --kanit yolunda 'araç sınırı' sonuçları ayri kategoride sayilir (sonuçsuz degil, besli toplam disi); ag yok, tmp_path."""
import pytest

from tools.trials import phase_table
from tests.test_phase_table import rec  # noqa: F401
from tests.test_phase_table_outcome5_fix939 import _build, _table  # noqa: F401


@pytest.fixture(autouse=True)
def _fresh_caches():
    phase_table.reset_caches()
    yield
    phase_table.reset_caches()


@pytest.mark.parametrize("raw,want", [
    ("araç sınırı (açık)", True), ("Araç Sınırı", True), ("  araç sınırı (açık; emek)", True),
    ("araç sınırıx", False), ("emek", False), ("", False), ("ortam", False),
])
def test_is_tool_limit(raw, want):
    assert phase_table.is_tool_limit(raw) is want


def _sections(out):
    sec = out[out.index("## Beşli sonuç (Fix #939)"):]
    tl = sec[sec.index("### araç sınırı (açık)"):sec.index("### sonuçsuz")]
    un = sec[sec.index("### sonuçsuz"):sec.index("### çelişki")]
    return sec, tl, un


def test_tool_limit_own_category(tmp_path, monkeypatch):
    d = _build(tmp_path, monkeypatch)
    kp = tmp_path / "kanit.md"
    kp.write_text(_table([("o/a", "çalışıyor-tam"), ("o/b", "araç sınırı (açık)"), ("o/c", "ortam"),
                          ("o/d", "emek"), ("o/e", ""), ("o/f", "kapsam dışı")]), encoding="utf-8")
    sec, tl, un = _sections(phase_table.render_closing(d, "BASE", "BASE^", phase_table.read_kanit(kp)))
    assert "- Hâlâ açık (araç sınırı): 1" in sec
    assert "- o/b (ham: 'araç sınırı (açık)')" in tl
    assert "o/b" not in un
    # beşli toplam: yalniz a, c, f baglanir; o/b toplama girmez
    assert "| **bağlanan toplam** | 3 |" in sec
    assert "| çalışır | 1 |" in sec and "| ortam | 1 |" in sec and "| kapsam dışı | 1 |" in sec


def test_emek_and_empty_stay_unresolved(tmp_path, monkeypatch):
    d = _build(tmp_path, monkeypatch)
    kp = tmp_path / "kanit.md"
    kp.write_text(_table([("o/a", "emek"), ("o/b", ""), ("o/c", "araç sınırı (açık)")]), encoding="utf-8")
    sec, tl, un = _sections(phase_table.render_closing(d, "BASE", "BASE^", phase_table.read_kanit(kp)))
    assert "- o/a (ham: 'emek')" in un and "- o/b (ham: '')" in un
    assert "o/a" not in tl and "o/b" not in tl and "- o/c" in tl
    assert "- Hâlâ açık (araç sınırı): 1" in sec


def test_no_tool_limit_reports_zero(tmp_path, monkeypatch):
    d = _build(tmp_path, monkeypatch)
    kp = tmp_path / "kanit.md"
    kp.write_text(_table([("o/a", "çalışıyor-tam")]), encoding="utf-8")
    sec, tl, _ = _sections(phase_table.render_closing(d, "BASE", "BASE^", phase_table.read_kanit(kp)))
    assert "- Hâlâ açık (araç sınırı): 0" in sec and "- yok" in tl


def test_without_flag_output_identical(tmp_path, monkeypatch):
    d = _build(tmp_path, monkeypatch)
    plain = phase_table.render_closing(d, "BASE", "BASE^")
    kp = tmp_path / "kanit.md"
    kp.write_text(_table([("o/a", "araç sınırı (açık)")]), encoding="utf-8")
    withk = phase_table.render_closing(d, "BASE", "BASE^", phase_table.read_kanit(kp))
    assert "araç sınırı" not in plain and "Beşli sonuç" not in plain
    # --kanit yalniz sona bolum ekler; onceki cikti birebir ayni
    assert withk.startswith(plain.rstrip("\n"))
    assert plain == phase_table.render_closing(d, "BASE", "BASE^", None)
