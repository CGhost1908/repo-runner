"""Fix #116: build dosyalarinda sabitlenen Java surumu Docker JDK imajina yansir."""
import pytest

from backend.services import polyglot


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("rel,text,expected", [
    ("build.gradle", "java { toolchain { languageVersion = JavaLanguageVersion.of(25) } }", 25),
    ("build-logic/src/main/kotlin/x.conventions.gradle.kts", "kotlin { jvmToolchain(25) }", 25),
    ("build.gradle", "sourceCompatibility = JavaVersion.VERSION_17", 17),
    ("build.gradle", "sourceCompatibility = JavaVersion.VERSION_1_8", 8),
    ("build.gradle", "sourceCompatibility = '11'", 11),
    ("pom.xml", "<properties><java.version>21</java.version></properties>", 21),
    ("pom.xml", "<maven.compiler.source>1.8</maven.compiler.source>", 8),
    ("build.gradle", "plugins { id 'java' }", None),
])
def test_java_version_pins(tmp_path, rel, text, expected):
    _w(tmp_path, rel, text)
    assert polyglot._java_version(tmp_path) == expected


def test_java_version_takes_max_and_ignores_build_output(tmp_path):
    _w(tmp_path, "build.gradle", "sourceCompatibility = JavaVersion.VERSION_17")
    _w(tmp_path, "buildSrc/build.gradle.kts", "jvmToolchain(21)")
    _w(tmp_path, "node_modules/x/build.gradle", "jvmToolchain(30)")
    assert polyglot._java_version(tmp_path) == 21


@pytest.mark.parametrize("version,tag", [(8, 8), (16, 17), (17, 17), (22, 25), (25, 25), (27, 27)])
def test_jdk_tag_rounds_up_to_lts(version, tag):
    assert polyglot._jdk_tag(version) == tag


def test_java_image_defaults_without_pin(tmp_path):
    assert polyglot._java_image(tmp_path, "maven") == "maven:3-eclipse-temurin-21"
    assert polyglot._java_image(tmp_path, "gradlew") == "gradle:8-jdk21"
    assert polyglot._java_image(tmp_path, "gradle") == "gradle:8-jdk21"


def test_gradle_wrapper_plan_uses_temurin_of_pinned_version(tmp_path):
    _w(tmp_path, "build.gradle", "plugins { id 'org.springframework.boot' }\njava { toolchain { "
                                 "languageVersion = JavaLanguageVersion.of(25) } }")
    _w(tmp_path, "gradlew", "#!/bin/sh\n")
    plan = polyglot._plan(tmp_path, 8080)
    assert plan["framework"] == "java_gradle" and plan["image"] == "eclipse-temurin:25-jdk"
    assert plan["run"].startswith("./gradlew bootRun")


def test_maven_plan_uses_pinned_version(tmp_path):
    _w(tmp_path, "pom.xml", "<project><properties><java.version>17</java.version></properties>"
                            "<artifactId>spring-boot</artifactId></project>")
    assert polyglot._plan(tmp_path, 8080)["image"] == "maven:3-eclipse-temurin-17"
