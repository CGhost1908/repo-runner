"""Fix #298: the 400-file build-file limit scans files nearest the repo root first (geoserver/geoserver-cloud).

geoserver-cloud: `src/pom.xml` holds the JDK pin, but an alphabetically earlier submodule directory contains
hundreds of real pom.xml files, so the limit was exhausted before `src/pom.xml` was read (JDK 21 chosen, pin 25).
No network, no subprocess.
"""
import pytest

from backend.services import polyglot


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(polyglot, "_fetch_parent_pom", lambda g, a, v: "")


def _pom(root, rel, release=None):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    props = f"<properties><maven.compiler.release>{release}</maven.compiler.release></properties>" if release else ""
    path.write_text(f"<project>{props}</project>", encoding="utf-8")


def test_shallow_pin_found_behind_many_deep_poms(tmp_path):
    for i in range(polyglot._JAVA_MAX_FILES + 50):
        _pom(tmp_path, f"a_sub/m{i:04d}/pom.xml")
    _pom(tmp_path, "pom.xml")
    _pom(tmp_path, "src/pom.xml", release=25)
    assert polyglot._java_version(tmp_path) == 25


def test_under_limit_keeps_all_files_scanned(tmp_path):
    _pom(tmp_path, "a/b/c/d/pom.xml", release=17)
    _pom(tmp_path, "pom.xml", release=11)
    assert polyglot._java_version(tmp_path) == 17


def test_no_pins_still_none(tmp_path):
    for i in range(polyglot._JAVA_MAX_FILES + 5):
        _pom(tmp_path, f"x/m{i}/pom.xml")
    assert polyglot._java_version(tmp_path) is None
