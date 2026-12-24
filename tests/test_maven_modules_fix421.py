"""Fix #421: cok modullu Maven'da calistirilacak modul secilir; uygulama bildirimi yoksa kutuphane."""
import pytest

from backend.services import maven_modules as mm
from backend.services import polyglot
from backend.services.detector import StackDetector

NS = '<project xmlns="http://maven.apache.org/POM/4.0.0">'
BOOT = "<plugin><groupId>org.springframework.boot</groupId><artifactId>spring-boot-maven-plugin</artifactId></plugin>"
APP = "package a;\n@SpringBootApplication\npublic class App { public static void main(String[] a) {} }\n"


def _w(root, rel, text):
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")


def _pom(modules=(), plugins="", deps="", packaging="", extra=""):
    if modules:
        packaging = "pom"
    return (f'<?xml version="1.0"?>\n{NS}' + (f"<packaging>{packaging}</packaging>" if packaging else "")
            + ("<modules>" + "".join(f"<module>{m}</module>" for m in modules) + "</modules>" if modules else "")
            + "".join(f"<dependency><artifactId>{d}</artifactId></dependency>" for d in deps.split())
            + f"<build><plugins>{plugins}</plugins></build>{extra}</project>")


def _app(root, path, deps="spring-boot-starter-web"):
    _w(root, f"{path}/pom.xml", _pom(plugins=BOOT, deps=deps))
    _w(root, f"{path}/src/main/java/a/App.java", APP)


@pytest.fixture
def docker_only(monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda t: "docker" if t == "docker" else None)


def test_terrakube_layout_runs_the_api_module(tmp_path, docker_only):
    _w(tmp_path, "pom.xml", _pom(("common", "registry", "executor", "api", "coverage"), extra="<!-- spring-boot -->"))
    _w(tmp_path, "common/pom.xml", _pom())
    _w(tmp_path, "coverage/pom.xml", _pom())
    for name in ("registry", "executor", "api"):
        _app(tmp_path, name)
    assert mm.select_module(tmp_path) == "api"
    run = StackDetector().analyze(tmp_path, 8301).run_command
    assert "-pl api -am install" in run
    assert "-pl api spring-boot:run -Dspring-boot.run.arguments=--server.port=8301" in run
    assert "exec:java" not in run and " package" not in run


def test_service_that_needs_docker_to_build_is_not_chosen(tmp_path):
    # rajadilipkolli/...-series-v2: jOOQ uretimi Testcontainers ister; webapp Keycloak ister; catalog yerel profille calisir
    _w(tmp_path, "pom.xml", _pom(("inventory-service", "catalog-service", "config-server", "retail-webapp", "e2e-tests")))
    _app(tmp_path, "inventory-service", "spring-boot-starter-webmvc testcontainers-jooq-codegen-maven-plugin")
    _app(tmp_path, "catalog-service", "spring-boot-starter-webflux")
    _app(tmp_path, "config-server", "spring-cloud-config-server")
    _app(tmp_path, "retail-webapp", "spring-boot-starter-webmvc spring-boot-starter-security-oauth2-client")
    _app(tmp_path, "e2e-tests", "spring-boot-starter-web")
    res = "catalog-service/src/main/resources/"
    _w(tmp_path, res + "application.properties", "server.port=18080\n")
    _w(tmp_path, res + "application-local.properties", "spring.r2dbc.url=r2dbc:postgresql://localhost:5432/appdb?maxIdleTime=PT60S\n")
    plan = polyglot._plan(tmp_path, 8301)
    assert "-pl catalog-service -am install" in plan["install"]
    assert "-Dspring-boot.run.profiles=local" in plan["run"]
    assert "Fix #421" in plan["note"]


def test_nested_modules_and_base_image_module(tmp_path):
    # geoserver-cloud: src -> apps -> geoserver; base-images/spring-boot yalniz imaj katmani
    root = tmp_path / "geoserver-cloud"
    _w(root, "pom.xml", _pom(("src",)))
    _w(root, "src/pom.xml", _pom(("base-images", "infrastructure/config", "geoserver")))
    _w(root, "src/base-images/pom.xml", _pom(("spring-boot",)))
    for path in ("src/base-images/spring-boot", "src/infrastructure/config", "src/geoserver"):
        _app(root, path, "")
    assert mm.select_module(root) == "src/geoserver"


def test_profile_is_not_forced_when_the_app_has_its_own_database(tmp_path):
    _w(tmp_path, "src/main/resources/application.yml", "spring.datasource.url: jdbc:h2:mem:x\n")
    _w(tmp_path, "src/main/resources/application-dev.yml", "url: jdbc:postgresql://localhost:5432/x\n")
    assert mm.local_profile(tmp_path) is None


def test_single_module_plan_is_unchanged(tmp_path):
    _w(tmp_path, "pom.xml", _pom(plugins=BOOT))
    _w(tmp_path, "src/main/java/a/App.java", APP)
    plan = polyglot._plan(tmp_path, 8301)
    assert mm.select_module(tmp_path) is None and mm.library_reason(tmp_path) is None
    assert plan["run"] == "mvn -q spring-boot:run -Dspring-boot.run.arguments=--server.port=8301" and "-pl" not in plan["install"]


def test_hostile_module_paths_and_entities_are_ignored(tmp_path):
    _w(tmp_path, "pom.xml", _pom(("../outside", "a;rm -rf x", "ok")))
    _app(tmp_path, "ok")
    assert [m.path for m in mm.modules(tmp_path)] == ["", "ok"]
    _w(tmp_path, "pom.xml", '<!DOCTYPE x [<!ENTITY a "b">]><project/>')
    assert mm.modules(tmp_path) == []


def test_published_framework_without_app_is_library(tmp_path, docker_only):
    # citrusframework/citrus: exec eklentisi yalniz sema uretir (phase), sunucu yalniz tools/ altinda
    codegen = ("<plugin><artifactId>exec-maven-plugin</artifactId><executions><execution><phase>generate-resources</phase>"
               "</execution></executions><configuration><mainClass>x.Gen</mainClass></configuration></plugin>")
    _w(tmp_path, "pom.xml", _pom(("core", "catalog", "tools"), plugins="<plugin><artifactId>central-publishing-maven-plugin</artifactId></plugin>"))
    _w(tmp_path, "core/pom.xml", _pom())
    _w(tmp_path, "core/src/main/java/c/CitrusApp.java", "class CitrusApp { public static void main(String[] a) {} }")
    _w(tmp_path, "catalog/pom.xml", _pom(plugins=codegen))
    _w(tmp_path, "tools/pom.xml", _pom(plugins="<plugin><artifactId>quarkus-maven-plugin</artifactId></plugin>"))
    stack = StackDetector().analyze(tmp_path, 8301)
    assert stack.framework == "library" and stack.run_command is None and any("Fix #421" in d for d in stack.detected_files)


def test_plain_jar_without_main_is_library(tmp_path):
    # ghosthack/turismo: packaging jar, main yok
    _w(tmp_path, "pom.xml", _pom(packaging="jar"))
    _w(tmp_path, "src/main/java/t/Turismo.java", "/**\n * public static void main(String[] args) { }\n */\npublic class Turismo { }")
    assert mm.library_reason(tmp_path)


@pytest.mark.parametrize("pom,source", [
    (_pom(packaging="war"), ""),
    (_pom(plugins="<plugin><artifactId>jetty-maven-plugin</artifactId></plugin>"), ""),
    (_pom(plugins="<plugin><artifactId>maven-shade-plugin</artifactId><mainClass>a.B</mainClass></plugin>"), ""),
    (_pom(extra="<properties><exec.mainClass>a.B</exec.mainClass></properties>"), ""),
    (_pom(), "class B { public static void main(String[] a) {} }"),
])
def test_runnable_projects_are_not_libraries(tmp_path, pom, source):
    _w(tmp_path, "pom.xml", pom)
    _w(tmp_path, "src/main/java/a/B.java", source)
    assert mm.library_reason(tmp_path) is None


def test_path_pattern_string_is_not_a_comment(tmp_path):
    _w(tmp_path, "pom.xml", _pom())
    _w(tmp_path, "src/main/java/a/B.java", 'class B { String p = "/**";\n public static void main(String[] a) {}\n /** son */ }')
    assert mm.library_reason(tmp_path) is None


def test_install_step_prints_progress_without_download_noise(tmp_path):
    # Fix #422: `mvn -q` derlerken hicbir sey yazmiyor, bekleme suresi uzayamiyordu (citrus, terrakube ~720 sn'de kesildi)
    _w(tmp_path, "pom.xml", _pom(plugins=BOOT))
    install = polyglot._plan(tmp_path, 8301)["install"]
    assert install.startswith("mvn -B ") and " -q" not in install and "TransferListener=warn" in install
