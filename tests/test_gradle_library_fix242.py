"""Fix #242: Gradle'da application/Spring Boot eklentisi yoksa kutuphane (out_of_scope); sunucu projeleri aynen kalir."""
from backend.services.detector import StackDetector
from backend.services import polyglot


def _w(d, name, text):
    f = d / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")


def test_library_multiproject_is_out_of_scope(tmp_path):
    # joke/spring-factory: java-library / java-platform alt projeleri, mainClass yalniz Maven wrapper gorevinde
    _w(tmp_path, "build.gradle", "plugins {\n id 'idea'\n}\nallprojects { group 'x' }\n")
    _w(tmp_path, "settings.gradle", "rootProject.name = 'sf'\ninclude 'annotations'\ninclude 'test'\n")
    _w(tmp_path, "annotations/build.gradle", "plugins {\n id 'java-library'\n id 'maven-publish'\n}\n")
    _w(tmp_path, "test/build.gradle", "plugins {\n id 'java'\n}\ntasks.register('w', JavaExec) {\n mainClass = 'org.apache.maven.wrapper.MavenWrapperMain'\n}\n")
    _w(tmp_path, "gradlew", "#!/bin/sh\n")
    assert polyglot._gradle_library_reason(tmp_path)
    stack = StackDetector().analyze(tmp_path, 8301)
    assert stack.framework == "library" and stack.run_command is None and not stack.services


def test_spring_boot_plugin_unchanged(tmp_path):
    _w(tmp_path, "build.gradle", "plugins {\n id 'org.springframework.boot' version '3.2.0'\n}\n")
    _w(tmp_path, "gradlew", "#!/bin/sh\n")
    assert polyglot._gradle_library_reason(tmp_path) is None
    assert StackDetector().analyze(tmp_path, 8301).framework != "library"


def test_application_plugin_in_subproject_unchanged(tmp_path):
    _w(tmp_path, "build.gradle", "plugins {\n id 'java'\n}\n")
    _w(tmp_path, "app/build.gradle.kts", 'plugins {\n id("application")\n}\napplication { mainClass.set("A") }\n')
    assert polyglot._gradle_library_reason(tmp_path) is None


def test_application_plugin_via_version_catalog_unchanged(tmp_path):
    _w(tmp_path, "build.gradle.kts", "plugins { alias(libs.plugins.boot) }\n")
    _w(tmp_path, "gradle/libs.versions.toml", '[plugins]\nboot = { id = "org.springframework.boot", version = "3" }\n')
    assert polyglot._gradle_library_reason(tmp_path) is None


def test_serving_dockerfile_keeps_docker_path(tmp_path):
    _w(tmp_path, "build.gradle", "plugins {\n id 'java-library'\n}\n")
    _w(tmp_path, "Dockerfile", "FROM gradle\nEXPOSE 8080\n")
    assert StackDetector().analyze(tmp_path, 8301).framework != "library"
