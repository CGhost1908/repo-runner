"""Fix #808: Spring Boot uygulamasi alt projedeyse yalniz o Gradle projesi calistirilir (cezarykluczynski/stapi)."""
import pytest

from backend.services import polyglot
from backend.services.gradle_modules import boot_module

APP = "@SpringBootApplication\npublic class Application {}\n"
CATALOG = '[versions]\nboot = "4"\n[plugins]\nspring-boot = { id = "org.springframework.boot", version.ref = "boot" }\nother = "x.y:1"\n'


def _repo(tmp_path, server="plugins {\n\talias(libs.plugins.spring.boot)\n\tid 'war'\n}\n", root="plugins { id 'java' }\n"):
    (tmp_path / "gradle").mkdir()
    (tmp_path / "gradle" / "libs.versions.toml").write_text(CATALOG, encoding="utf-8")
    (tmp_path / "settings.gradle").write_text("rootProject.name = 'stapi'\ninclude 'model'\ninclude 'server'\n", encoding="utf-8")
    (tmp_path / "build.gradle").write_text(root, encoding="utf-8")
    (tmp_path / "model").mkdir()
    (tmp_path / "model" / "build.gradle").write_text("plugins { id 'java-library' }\n", encoding="utf-8")
    _module(tmp_path, "server", server)


def _module(tmp_path, name, build, source=APP):
    main = tmp_path / name / "src" / "main" / "java"
    main.mkdir(parents=True)
    (main / "Application.java").write_text(source, encoding="utf-8")
    (tmp_path / name / "build.gradle").write_text(build, encoding="utf-8")


def test_only_the_boot_project_is_built_and_run(tmp_path):
    _repo(tmp_path)
    plan = polyglot._plan(tmp_path, 8308)
    assert plan["install"].endswith(":server:build -x test -x check")
    assert plan["run"].endswith(":server:bootRun --args=--server.port=8308")


@pytest.mark.parametrize("server", [
    "plugins { id 'org.springframework.boot' version '3.5.0' }",
    'plugins { id("org.springframework.boot") }',
    "apply plugin: 'org.springframework.boot'",
])
def test_plugin_forms(tmp_path, server):
    _repo(tmp_path, server)
    assert boot_module(tmp_path) == ":server"


@pytest.mark.parametrize("settings", ["include ':model', ':server'\n", 'include(\n    "model",\n    "server",\n)\n', "include 'model',\n  'server'\n"])
def test_settings_forms(tmp_path, settings):
    _repo(tmp_path)
    (tmp_path / "settings.gradle").write_text(settings, encoding="utf-8")
    assert boot_module(tmp_path) == ":server"


def test_nested_project_path(tmp_path):
    _repo(tmp_path, "plugins { id 'java' }")
    (tmp_path / "settings.gradle").write_text("include 'apps:web'\n", encoding="utf-8")
    _module(tmp_path, "apps/web", "plugins { id 'org.springframework.boot' }")
    assert boot_module(tmp_path) == ":apps:web"


def test_no_guess_when_unsure(tmp_path):
    _repo(tmp_path)
    (tmp_path / "settings.gradle").write_text("include 'server', 'admin'\n", encoding="utf-8")
    _module(tmp_path, "admin", "plugins { id 'org.springframework.boot' }")
    assert boot_module(tmp_path) is None
    assert polyglot._plan(tmp_path, 8308)["run"].endswith("gradle run")


@pytest.mark.parametrize("server, root", [
    ("plugins { id 'java' }", "plugins { id 'java' }"),
    ("plugins { id 'org.springframework.boot' version '3' apply false }", ""),
    ("plugins { id 'org.springframework.boot' }", "plugins { id 'org.springframework.boot' version '3' }"),
])
def test_other_layouts_are_unchanged(tmp_path, server, root):
    _repo(tmp_path, server, root)
    assert boot_module(tmp_path) is None
