"""Fix #185: maven-enforcer requireJavaVersion alt siniri Maven JDK imajini belirler (anshar, geoserver-cloud)."""
import pytest

from backend.services import polyglot


def _pom(rule):
    return ("<project><artifactId>spring-boot</artifactId><build><plugins><plugin>"
            "<artifactId>maven-enforcer-plugin</artifactId><configuration><rules>"
            f"<requireJavaVersion>{rule}</requireJavaVersion></rules></configuration></plugin></plugins></build></project>")


@pytest.mark.parametrize("rule,expected", [
    ("<version>[25,)</version>", 25),
    ("<message>x</message>\n  <version>25</version>", 25),
    ("<version> [ 17 , )</version>", 17),
    ("<version>[1.8,)</version>", 8),
    ("<version>(,25)</version>", None),
    ("<version>${java.version}</version>", None),
])
def test_enforcer_lower_bound(tmp_path, rule, expected):
    (tmp_path / "pom.xml").write_text(_pom(rule), encoding="utf-8")
    assert polyglot._java_version(tmp_path) == expected


def test_enforcer_in_child_module_and_max_with_other_pins(tmp_path):
    (tmp_path / "pom.xml").write_text("<project><properties><java.version>21</java.version></properties></project>",
                                      encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "pom.xml").write_text(_pom("<version>[25,)</version>"), encoding="utf-8")
    assert polyglot._java_version(tmp_path) == 25
    assert polyglot._java_image(tmp_path, "maven") == "maven:3-eclipse-temurin-25"


def test_maven_plan_uses_enforcer_jdk(tmp_path):
    (tmp_path / "pom.xml").write_text(_pom("<version>[25,)</version>"), encoding="utf-8")
    assert polyglot._plan(tmp_path, 8080)["image"] == "maven:3-eclipse-temurin-25"


def test_unaffected_projects_keep_default_image(tmp_path):
    (tmp_path / "pom.xml").write_text("<project><artifactId>spring-boot</artifactId></project>", encoding="utf-8")
    assert polyglot._java_image(tmp_path, "maven") == "maven:3-eclipse-temurin-21"
    assert polyglot._plan(tmp_path, 8080)["image"] == "maven:3-eclipse-temurin-21"
    (tmp_path / "pom.xml").write_text("<project><properties><java.version>17</java.version></properties>"
                                      "<artifactId>spring-boot</artifactId></project>", encoding="utf-8")
    assert polyglot._plan(tmp_path, 8080)["image"] == "maven:3-eclipse-temurin-17"
