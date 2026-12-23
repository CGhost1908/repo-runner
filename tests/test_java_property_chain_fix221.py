"""Fix #221: JDK surumu, ozellik zincirinde ve build dosyasi sinirinda kacmasin (geoserver/geoserver-cloud).

geoserver-cloud: kok pom.xml sadece `<module>src</module>`; `java.sdk.version=25` ve `requireJavaVersion
[${java.sdk.version},)` src/pom.xml'de. Alfabetik sirada geoserver_submodule/ (~2000 xml) src/'den once gelir ve
eski 400'luk sinir (her .xml sayiliyordu) pom'a hic ulasmiyordu -> maven:3-eclipse-temurin-21 ve
`Detected JDK 21 ... not in the allowed range [25,)`. Ag ve gercek alt surec yok.
"""
import pytest

from backend.services import polyglot


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    calls = []
    monkeypatch.setattr(polyglot, "_fetch_parent_pom", lambda g, a, v: calls.append((g, a, v)) or "")
    return calls


def _write(root, name, body):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


_RULE = ("<build><plugins><plugin><artifactId>maven-enforcer-plugin</artifactId><configuration><rules>"
         "<requireJavaVersion><version>[${java.sdk.version},)</version></requireJavaVersion>"
         "</rules></configuration></plugin></plugins></build>")


def _geoserver_like(root, noise):
    _write(root, "pom.xml", "<project><artifactId>gs-cloud-parent</artifactId><modules><module>src</module></modules></project>")
    for i in range(noise):
        _write(root, f"geoserver_submodule/geoserver/data/conf{i:04d}.xml", "<conf/>")
    _write(root, "src/pom.xml", "<project><parent><artifactId>gs-cloud-parent</artifactId></parent><artifactId>gs-cloud</artifactId>"
                                "<properties><java.sdk.version>25</java.sdk.version>"
                                "<maven.compiler.release>${java.version}</maven.compiler.release></properties>"
                                f"{_RULE}</project>")


def test_pom_after_many_non_build_xml_files_is_still_read(tmp_path):
    _geoserver_like(tmp_path, noise=450)
    assert polyglot._java_version(tmp_path) == 25
    assert polyglot._java_image(tmp_path, "maven") == "maven:3-eclipse-temurin-25"
    assert polyglot._plan(tmp_path, 8080)["image"] == "maven:3-eclipse-temurin-25"


def test_build_file_cap_itself_is_unchanged(tmp_path, monkeypatch):
    """Sinir yalniz gercek build dosyalarini sayar; ama yine vardir (aralik: 400 pom)."""
    monkeypatch.setattr(polyglot, "_JAVA_MAX_FILES", 5)
    for i in range(5):
        _write(tmp_path, f"m{i}/pom.xml", "<project/>")
    _write(tmp_path, "z/pom.xml", "<project><properties><java.version>25</java.version></properties></project>")
    assert polyglot._java_version(tmp_path) is None
    _write(tmp_path, "m0/pom.xml", "<project><properties><java.version>17</java.version></properties></project>")
    assert polyglot._java_version(tmp_path) == 17


@pytest.mark.parametrize("pom,expected", [
    ("<properties><jdk.level>${base.jdk}</jdk.level><base.jdk>17</base.jdk></properties>"
     "<build><plugins><plugin><configuration><release>${jdk.level}</release></configuration></plugin></plugins></build>", 17),
    ("<properties><java.version>${my.jdk}</java.version><my.jdk>25</my.jdk></properties>", 25),
    ("<properties><maven.compiler.release>${rel}</maven.compiler.release><rel>1.8</rel></properties>", 8),
    ("<properties><maven.compiler.source>${undefined.thing}</maven.compiler.source></properties>", None),
    ("<properties><maven.compiler.release>${a}</maven.compiler.release><a>${b}</a><b>${a}</b></properties>", None),
    ("<properties><java.version>${a}</java.version><a>latest</a></properties>", None),
])
def test_pin_property_chain_in_one_pom(tmp_path, pom, expected):
    _write(tmp_path, "pom.xml", f"<project><artifactId>x</artifactId>{pom}</project>")
    assert polyglot._java_version(tmp_path) == expected


def test_pin_property_defined_in_other_local_module(tmp_path, no_network):
    _write(tmp_path, "pom.xml", "<project><properties><jdk.base>21</jdk.base></properties></project>")
    _write(tmp_path, "app/pom.xml", "<project><properties><maven.compiler.release>${jdk.base}</maven.compiler.release>"
                                    "</properties></project>")
    assert polyglot._java_version(tmp_path) == 21
    assert polyglot._java_image(tmp_path, "maven") == "maven:3-eclipse-temurin-21"
    assert no_network == []


def test_unresolvable_pin_does_not_fetch_remote_parent_properties(tmp_path, no_network):
    """Uzak parent yalniz enforcer icin (Fix #197) okunur; ozellik zinciri yalniz yerel pom'larla cozulur."""
    _write(tmp_path, "pom.xml", "<project><parent><groupId>g</groupId><artifactId>p</artifactId><version>1</version></parent>"
                                "<properties><java.version>${from.remote.parent}</java.version></properties></project>")
    assert polyglot._java_version(tmp_path) is None
    assert no_network == [("g", "p", "1")]  # #197 davranisi aynen: pin bulunamadigi icin parent denenir


def test_higher_of_chain_and_enforcer_wins(tmp_path):
    _write(tmp_path, "pom.xml", "<project><properties><java.sdk.version>25</java.sdk.version>"
                                "<maven.compiler.release>${low}</maven.compiler.release><low>17</low></properties>"
                                f"{_RULE}</project>")
    assert polyglot._java_version(tmp_path) == 25


# --- regresyon: surum bildirmeyen ve etiketi zaten dogru bulunan projeler birebir ayni ---
def test_undeclared_maven_keeps_default(tmp_path):
    _write(tmp_path, "pom.xml", "<project><artifactId>spring-boot</artifactId></project>")
    for i in range(450):
        _write(tmp_path, f"conf/c{i}.xml", "<c/>")
    assert polyglot._java_version(tmp_path) is None
    assert polyglot._java_image(tmp_path, "maven") == "maven:3-eclipse-temurin-21"
    assert polyglot._plan(tmp_path, 8080)["image"] == "maven:3-eclipse-temurin-21"


@pytest.mark.parametrize("pin,image", [("17", "maven:3-eclipse-temurin-17"), ("21", "maven:3-eclipse-temurin-21"),
                                       ("11", "maven:3-eclipse-temurin-11"), ("1.8", "maven:3-eclipse-temurin-8")])
def test_literal_pins_unchanged(tmp_path, pin, image):
    _write(tmp_path, "pom.xml", f"<project><properties><java.version>{pin}</java.version></properties></project>")
    assert polyglot._java_image(tmp_path, "maven") == image


def test_gradle_projects_unchanged(tmp_path):
    _write(tmp_path, "build.gradle", "java { toolchain { languageVersion = JavaLanguageVersion.of(17) } }")
    assert polyglot._java_version(tmp_path) == 17
    assert polyglot._java_image(tmp_path, "gradlew") == "eclipse-temurin:17-jdk"
    (tmp_path / "build.gradle").unlink()
    assert polyglot._java_image(tmp_path, "gradle") == "gradle:8-jdk21"
