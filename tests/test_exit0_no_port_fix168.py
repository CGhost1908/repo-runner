"""Fix #168: web sunucusu olmayan Spring Boot / Go depolari 'exit 0, port acilmadi' yerine kapsam disi."""
import pytest

from backend.services.detector import StackDetector
from backend.services.detector_langs import jvm_go_non_web

POM = ("<project><parent><artifactId>spring-boot-starter-parent</artifactId></parent><dependencies>"
       "<dependency><groupId>org.springframework.boot</groupId><artifactId>{a}</artifactId></dependency>"
       "</dependencies></project>")
RUNNER = "@SpringBootApplication\nclass Application : CommandLineRunner\n"


def _write(root, files):
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _bot(artifact="spring-boot-starter", code=RUNNER):
    return {"pom.xml": POM.format(a=artifact), "src/main/kotlin/Application.kt": code}


def test_spring_batch_bot_is_cli(tmp_path):
    _write(tmp_path, _bot())
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "cli" and info.run_command is None


def test_publishing_starter_with_examples_is_library(tmp_path):
    _write(tmp_path, {"build.gradle.kts": 'plugins { alias(libs.plugins.spring.boot)\n alias(libs.plugins.publish) }',
                      "examples/a/src/main/java/A.java": "class A implements CommandLineRunner {}"})
    assert jvm_go_non_web(tmp_path, "java_gradle_docker")[0] == "library"


@pytest.mark.parametrize("files", [
    _bot("spring-boot-starter-web"),
    _bot("spring-boot-starter-actuator"),
    _bot(code=RUNNER + "@RestController\nclass C\n"),
    _bot(code="@SpringBootApplication\nclass Application\n"),
    {**_bot(), "Dockerfile": "FROM eclipse-temurin:21\nEXPOSE 8080\n"},
    {**_bot(), "src/main/resources/application.properties": "server.port=8080\n"},
])
def test_spring_server_or_doubt_keeps_command(tmp_path, files):
    _write(tmp_path, files)
    assert jvm_go_non_web(tmp_path, "java_maven_docker") is None
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework.startswith("java") and info.run_command


GO_LIB = {"go.mod": "module x\n", "lib.go": "package comet\n", "cmd/test_unified/main.go": "package main\nfunc main() {}\n"}


def test_go_library_with_test_program_is_library(tmp_path):
    _write(tmp_path, GO_LIB)
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "library" and info.run_command is None


@pytest.mark.parametrize("extra", [
    {"cmd/server/main.go": 'package main\nimport "net/http"\nfunc main() { http.ListenAndServe(":80", nil) }\n'},
    {"go.mod": "module x\nrequire github.com/gin-gonic/gin v1.0.0\n"},
    {"lib.go": "package main\nfunc main() {}\n"},
])
def test_go_server_or_doubt_is_not_excluded(tmp_path, extra):
    _write(tmp_path, {**GO_LIB, **extra})
    assert jvm_go_non_web(tmp_path, "go_docker") is None
