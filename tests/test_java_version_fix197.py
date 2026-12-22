"""Fix #197: requireJavaVersion degeri ozellik (${...}) ya da depoda olmayan parent POM'dan geliyorsa da JDK imaji secilir.

geoserver/geoserver-cloud: kuralda `[${java.sdk.version},)`, ozellik src/pom.xml'de 25.
entur/anshar: kural entur superpom parent'inda (`${java.version}` = 25). Ag sahtedir.
"""
import pytest

from backend.services import polyglot


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    calls = []
    monkeypatch.setattr(polyglot, "_fetch_parent_pom", lambda g, a, v: calls.append((g, a, v)) or "")
    return calls


def _rule(version):
    return ("<build><plugins><plugin><artifactId>maven-enforcer-plugin</artifactId><executions><execution>"
            f"<configuration><rules><requireJavaVersion><version>{version}</version></requireJavaVersion>"
            "</rules></configuration></execution></executions></plugin></plugins></build>")


def test_placeholder_resolved_from_other_module(tmp_path):
    (tmp_path / "pom.xml").write_text(f"<project><artifactId>root</artifactId>{_rule('[${java.sdk.version},)')}</project>",
                                      encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "pom.xml").write_text(
        "<project><properties><java.sdk.version>25</java.sdk.version></properties></project>", encoding="utf-8")
    assert polyglot._java_version(tmp_path) == 25
    assert polyglot._java_image(tmp_path, "maven") == "maven:3-eclipse-temurin-25"


def test_placeholder_chain_and_unresolved(tmp_path):
    (tmp_path / "pom.xml").write_text(
        "<project><properties><a>${b}</a><b>17</b></properties>" + _rule("${a}") + "</project>", encoding="utf-8")
    assert polyglot._java_version(tmp_path) == 17
    (tmp_path / "pom.xml").write_text("<project>" + _rule("${nope}") + "</project>", encoding="utf-8")
    assert polyglot._java_version(tmp_path) is None
    assert polyglot._java_image(tmp_path, "maven") == "maven:3-eclipse-temurin-21"


_PARENT = ("<project><parent><groupId>org.entur.ror</groupId><artifactId>superpom</artifactId>"
           "<version>7.7.0</version></parent><artifactId>anshar</artifactId></project>")
_SUPERPOM = ("<project><properties><java.version>25</java.version></properties>" + _rule("${java.version}")
             + "</project>")


def test_external_parent_enforcer(tmp_path, monkeypatch):
    (tmp_path / "pom.xml").write_text(_PARENT, encoding="utf-8")
    seen = []
    monkeypatch.setattr(polyglot, "_fetch_parent_pom", lambda g, a, v: seen.append((g, a, v)) or _SUPERPOM)
    assert polyglot._java_image(tmp_path, "maven") == "maven:3-eclipse-temurin-25"
    assert seen == [("org.entur.ror", "superpom", "7.7.0")]


def test_parent_failure_keeps_default(tmp_path):
    (tmp_path / "pom.xml").write_text(_PARENT, encoding="utf-8")
    assert polyglot._java_image(tmp_path, "maven") == "maven:3-eclipse-temurin-21"


def test_parent_only_contributes_enforcer_not_java_version(tmp_path, monkeypatch):
    (tmp_path / "pom.xml").write_text(_PARENT, encoding="utf-8")
    monkeypatch.setattr(polyglot, "_fetch_parent_pom",
                        lambda g, a, v: "<project><properties><java.version>17</java.version></properties></project>")
    assert polyglot._java_image(tmp_path, "maven") == "maven:3-eclipse-temurin-21"


def test_no_fetch_for_spring_boot_parent_local_parent_or_pinned(tmp_path, no_network):
    boot = ("<project><parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent"
            "</artifactId><version>3.2.0</version></parent></project>")
    (tmp_path / "pom.xml").write_text(boot, encoding="utf-8")
    assert polyglot._java_version(tmp_path) is None
    (tmp_path / "pom.xml").write_text(_PARENT.replace("org.entur.ror", "x.y"), encoding="utf-8")
    (tmp_path / "m").mkdir()
    (tmp_path / "m" / "pom.xml").write_text("<project><artifactId>superpom</artifactId></project>", encoding="utf-8")
    assert polyglot._java_version(tmp_path) is None
    (tmp_path / "pom.xml").write_text(_PARENT.replace("</project>", "<properties><java.version>17</java.version>"
                                                      "</properties></project>"), encoding="utf-8")
    (tmp_path / "m" / "pom.xml").unlink()
    assert polyglot._java_version(tmp_path) == 17
    assert no_network == []
