"""Fix #423: uygulama eklentisi yalniz test/ornek projelerinde uygulanan, yayimlanan Gradle deposu kutuphanedir."""
import pytest

from backend.services import polyglot
from backend.services.detector import StackDetector

# joinfaces/joinfaces satirlari
JOINFACES = {
    "build.gradle": "plugins {\n    id 'base'\n    id \"io.freefair.lombok\" apply false\n    id 'org.jreleaser' version '1.27.0'\n}\n",
    "settings.gradle": "include 'joinfaces-starters:weld-spring-boot-starter'\ninclude 'test-projects:jetty-mojarra'\n",
    "buildSrc/build.gradle": 'dependencies {\n    api "org.springframework.boot:spring-boot-gradle-plugin:$springBootVersion"\n}\n',
    "joinfaces-autoconfigure/build.gradle": "plugins { id 'java-library' }\ndependencies { api 'org.springframework.boot:spring-boot-starter-web' }\n",
    "test-projects/build.gradle": 'subprojects {\n    apply plugin: "application"\n    apply plugin: "org.springframework.boot"\n    application {\n    }\n}\n',
}


def _w(root, files):
    for rel, text in files.items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")


def test_only_test_projects_apply_the_application_plugin(tmp_path):
    _w(tmp_path, JOINFACES)
    stack = StackDetector().analyze(tmp_path, 8301)
    assert stack.framework == "library" and any("Fix #423" in d for d in stack.detected_files)


@pytest.mark.parametrize("extra", [
    {"server/build.gradle": "plugins { id 'org.springframework.boot' }\n"},
    {"server/build.gradle.kts": 'plugins { id("application") }\n'},
    {"server/build.gradle": "plugins { alias(libs.plugins.spring.boot) }\n"},
    {"buildSrc/src/main/groovy/app.gradle": "plugins { id 'org.springframework.boot' }\n"},
    {"server/src/main/java/A.java": "@SpringBootApplication\nclass A {}\n", "server/build.gradle": "apply from: '../boot.gradle'\n"},
    {"build.gradle": "plugins { id 'base' }\n"},  # yayimlanmiyor: karar verilmez
])
def test_real_or_uncertain_apps_are_unchanged(tmp_path, extra):
    _w(tmp_path, {**JOINFACES, **extra})
    assert polyglot._gradle_library_reason(tmp_path) is None
