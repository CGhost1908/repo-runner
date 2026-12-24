"""Madde 10ab: yeahhe365/AMC-WebUI GERILEMESI (Fix #224 gereksiz konteynere aliyordu).

Kanit: results.jsonl 1419: a9fec14 yerel Node 24 ile success (125,9 sn, framework node); e739a7f vite_docker (node:26),
980,4 sn no_health_response. Repo: `.nvmrc` = 26, `engines.node` = ">=24 <27", yerel Node 24.19.0 aralikta.
Kural: engines bir ARALIK ve yerel ana surum onu KESIN karsiliyorsa .nvmrc konteynere gecirmez.
Hicbir test surec, Docker ya da ag kullanmaz.
"""
import json

import pytest

from backend.services import node_pm

NATIVE = 24


def _repo(d, engines=None, nvmrc=None):
    data = {"name": "x"}
    if engines is not None:
        data["engines"] = {"node": engines}
    (d / "package.json").write_text(json.dumps(data), encoding="utf-8")
    if nvmrc is not None:
        (d / ".nvmrc").write_text(nvmrc, encoding="utf-8")


def test_amc_shape_range_satisfied_keeps_native(tmp_path):
    _repo(tmp_path, ">=24 <27", "26\n")
    assert node_pm.newer_node_major(tmp_path, NATIVE) is None


@pytest.mark.parametrize("spec", [">=24 <27", ">=24", ">=20.0.0 <25", ">= 22 < 30", ">23", ">=24.x <27.0.0", ">=18,<25"])
def test_satisfied_ranges(tmp_path, spec):
    _repo(tmp_path, spec)
    assert node_pm.engines_range_allows_native(tmp_path, NATIVE) is True


@pytest.mark.parametrize("spec", [
    ">=26", ">=25 <27", ">=24.5.0", ">24", "<24", ">=20 <24", "^26.14.0", "~24.1.0", "24", "24 || 26",
    "20 - 26", "*", "lts/*", "", None, 24, ">=24 foo",
])
def test_unsatisfied_or_uncertain_ranges_are_false(tmp_path, spec):
    _repo(tmp_path, spec)
    assert node_pm.engines_range_allows_native(tmp_path, NATIVE) is False


def test_no_engines_or_broken_package_json_is_false(tmp_path):
    assert node_pm.engines_range_allows_native(tmp_path, NATIVE) is False
    (tmp_path / "package.json").write_text("{not json", encoding="utf-8")
    assert node_pm.engines_range_allows_native(tmp_path, NATIVE) is False


def test_nvmrc_newer_without_engines_still_containerizes(tmp_path):
    _repo(tmp_path, None, "26")
    assert node_pm.newer_node_major(tmp_path, NATIVE) == 26


def test_nvmrc_newer_and_range_not_satisfied_still_containerizes(tmp_path):
    _repo(tmp_path, ">=26 <28", "26")
    assert node_pm.newer_node_major(tmp_path, NATIVE) == 26


def test_strict_engines_newer_unchanged_fix224(tmp_path):
    _repo(tmp_path, "^26.14.0")
    assert node_pm.newer_node_major(tmp_path, NATIVE) == 26


def test_unknown_native_unchanged(tmp_path):
    _repo(tmp_path, ">=24 <27", "26")
    assert node_pm.newer_node_major(tmp_path, None) is None
