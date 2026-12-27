"""Fix #860: engines acik bir ust sinir yaziyorsa (`>=22 <23`) ve yerel Node (24) onu reddediyorsa, araligi karsilayan en yuksek
ana surum secilir: yerel yolda (node_pm.newer_node_major -> detector) ve imaj secimde (node_engine_range.container_major).

Kanit (shipkeepdev/shipkeep aea9372): `[WARN] Unsupported engine: wanted: {"node":">=22 <23"} (current: {"node":"v24.19.0"})`
(shipkeepdev__shipkeep__aea9372.log:8). Eski kural yalniz DAHA YENI bildirimi konteynere aliyordu (node_pm.newer_node_major `major <= native -> None`).
Aralik yoksa ya da uyan surum yoksa davranis birebir ayni. Ag, Docker ve surec yok.
"""
import json

import pytest

from backend.services import node_engine_range, node_pm

NATIVE = 24


def _pkg(d, engines=None, **extra):
    data = {"name": "x", **extra}
    if engines is not None:
        data["engines"] = {"node": engines}
    d.mkdir(parents=True, exist_ok=True)
    (d / "package.json").write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize("spec,want", [(">=22 <23", 22), (">=20 <24", 23), (">=18 <=22", 22), (">=18 <21", 20), (">= 20 < 22", 21)])
def test_upper_bound_picks_highest_fitting_major(tmp_path, spec, want):
    _pkg(tmp_path, spec)
    assert node_engine_range.upper_bound_major(tmp_path, NATIVE) == want
    assert node_pm.newer_node_major(tmp_path, NATIVE) == want  # yerel yol


def test_local_path_even_with_nvmrc_and_package_manager(tmp_path):
    _pkg(tmp_path, ">=22 <23", packageManager="pnpm@11.28.6")
    (tmp_path / ".nvmrc").write_text("22\n", encoding="utf-8")
    assert node_pm.newer_node_major(tmp_path, NATIVE) == 22


def test_root_engines_apply_to_subpackage(tmp_path):
    _pkg(tmp_path, ">=22 <23")
    _pkg(tmp_path / "apps" / "api")
    assert node_pm.newer_node_major(tmp_path / "apps" / "api", NATIVE) == 22


def test_subpackage_engines_win_over_root(tmp_path):
    _pkg(tmp_path, ">=18 <19")
    _pkg(tmp_path / "web", ">=20 <21")
    assert node_engine_range.upper_bound_major(tmp_path / "web", NATIVE) == 20


def test_image_choice_uses_same_rule(tmp_path):
    _pkg(tmp_path, ">=22 <23")
    assert node_engine_range.container_major([], tmp_path, NATIVE) == 22


@pytest.mark.parametrize("spec", [">=18", ">=24", ">=20 <27", ">=24 <27", "^24", "24.x", "~22.1.0", "22", "*", "lts/*", "", ">=26 <28", "<14", "<23", "<=22", "<20", "foo <23"])
def test_no_upper_bound_or_nothing_fits_keeps_old_behaviour(tmp_path, spec):
    _pkg(tmp_path, spec)
    assert node_engine_range.upper_bound_major(tmp_path, NATIVE) is None
    assert node_engine_range.container_major([], tmp_path, NATIVE) == NATIVE


def test_unbounded_ge_18_native_stays_local(tmp_path):
    _pkg(tmp_path, ">=18")
    assert node_pm.newer_node_major(tmp_path, NATIVE) is None


def test_newer_nvmrc_without_upper_bound_still_containerizes(tmp_path):  # deepword / nerimity bicimi: yeni bildirim
    _pkg(tmp_path, ">=26.0.0")
    (tmp_path / ".nvmrc").write_text("26\n", encoding="utf-8")
    assert node_pm.newer_node_major(tmp_path, NATIVE) == 26
    _pkg(tmp_path, ">=26 <28")
    assert node_pm.newer_node_major(tmp_path, NATIVE) == 26  # ust sinir var ama alt major uymuyor: eski yol


def test_no_package_json_or_broken_json(tmp_path):
    assert node_engine_range.upper_bound_major(tmp_path, NATIVE) is None
    (tmp_path / "package.json").write_text("{nope", encoding="utf-8")
    assert node_engine_range.upper_bound_major(tmp_path, NATIVE) is None
    assert node_pm.newer_node_major(tmp_path, NATIVE) is None
    assert node_pm.newer_node_major(tmp_path, None) is None


def test_yarn_rejection_still_wins_when_it_fits_bound(tmp_path):
    _pkg(tmp_path, ">=18 <23")
    assert node_engine_range.container_major([], tmp_path, 20) == 20  # yerel zaten aralikta
