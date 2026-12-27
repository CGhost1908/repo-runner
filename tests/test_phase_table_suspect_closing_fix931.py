"""Fix #931: --closing ciktisi 105 ici 'cozuldu' kayitlarini temiz/supheli ayirir (report.suspect_success_rows, #928); ag yok."""
import json

import pytest

from tools.trials import phase_table
from tests.test_phase_table import CLASSIFY_SRC, fake_git_factory, rec  # noqa: F401


@pytest.fixture(autouse=True)
def _fresh_caches():
    phase_table.reset_caches()
    yield
    phase_table.reset_caches()


def _setup(tmp_path, monkeypatch, news, base_repos):
    """base_repos: evre basinda basarisiz (105 kumesi); news: sonraki kayitlar (105 disi repolar da olabilir)."""
    base = "\n".join(json.dumps(rec(r, 100 + i)) for i, r in enumerate(base_repos)) + "\n"
    monkeypatch.setattr(phase_table, "git", _git(base))
    res = tmp_path / "results.jsonl"
    res.write_text(base + "".join(json.dumps(r) + "\n" for r in news), encoding="utf-8")
    q, lo = tmp_path / "queue.txt", tmp_path / "leftovers.md"
    q.write_text("", encoding="utf-8")
    lo.write_text("", encoding="utf-8")
    return phase_table.build(res, q, lo, "BASE", "BASE^")


def _git(base_results):
    def fake(*args):
        if args[0] == "rev-list":
            return ""
        if args[0] == "log":
            return args[-1] + "\n"
        ref = args[1]
        return base_results if ref.endswith("results.jsonl") else CLASSIFY_SRC
    return fake


def ok(repo, at, **kw):
    kw = {"run_s": 100.0, "root_status": {"3000": 200}, **kw}
    return rec(repo, at, verdict="success", log=[], **kw)


IN = ["o/clean", "o/redir", "o/r404", "o/slow", "o/multi"]


def _news():
    return [ok("o/clean", 200),
            ok("o/redir", 201, redirect_external="https://x.example/"),
            ok("o/r404", 202, root_status={"3000": 404}),
            ok("o/slow", 203, run_s=950.0),
            ok("o/multi", 204, run_s=1200.0, root_status={"3000": 404}, redirect_external="https://y.example/")]


def test_clean_and_suspect_split(tmp_path, monkeypatch):
    d = _setup(tmp_path, monkeypatch, _news(), IN)
    assert d["solved_total"] == 5
    assert d["suspect_solved"] == {"o/redir": "redirect_external", "o/r404": "root_404_unverified",
                                   "o/slow": ">900s",
                                   "o/multi": "redirect_external, root_404_unverified, >900s"}
    out = phase_table.render_closing(d, "BASE", "BASE^")
    assert "105 içi 'çözüldü': **5**; temiz: **1**; şüpheli (oranlara dahil): **4**" in out
    assert ("- şüpheli: o/multi (redirect_external, root_404_unverified, >900s); o/r404 (root_404_unverified); "
            "o/redir (redirect_external); o/slow (>900s)\n") in out
    assert out.index("## Kategori sayıları") < out.index("## Çözüldü dürüstlük") < out.index("## Repo tablosu")


def test_suspect_outside_105_not_mixed(tmp_path, monkeypatch):
    news = _news() + [ok("o/outside", 300, redirect_external="https://z.example/", run_s=2000.0)]
    d = _setup(tmp_path, monkeypatch, news, IN)
    assert "o/outside" not in d["suspect_solved"] and d["solved_total"] == 5
    assert "o/outside" not in phase_table.render_closing(d, "BASE", "BASE^")


def test_zero_suspect_prints_clean(tmp_path, monkeypatch):
    d = _setup(tmp_path, monkeypatch, [ok("o/clean", 200)], ["o/clean"])
    out = phase_table.render_closing(d, "BASE", "BASE^")
    assert d["suspect_solved"] == {}
    assert "temiz: **1**; şüpheli (oranlara dahil): **0**" in out and "- şüpheli: 0\n" in out


def test_categories_and_rates_unchanged(tmp_path, monkeypatch):
    d = _setup(tmp_path, monkeypatch, _news(), IN)
    clean = _setup(tmp_path, monkeypatch, [ok(r, 200 + i) for i, r in enumerate(IN)], IN)
    # supheli kayitlar da cozuldu sayilir: kategori ve oran temiz esdegerle birebir ayni
    assert [r["closing"] for r in d["rows"]] == [r["closing"] for r in clean["rows"]] == ["çözüldü"] * 5
    assert d["rate"] == clean["rate"] and d["rate"]["success"] == 5
    out = phase_table.render_closing(d, "BASE", "BASE^")
    assert "| çözüldü | 5 |" in out and "| **toplam** | 5 |" in out
    assert "| repo | evre başı sınıf | son sınıf | son kayıt saati | kategori | ilgili Fix |" in out
