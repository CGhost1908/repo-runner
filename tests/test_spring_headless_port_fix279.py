"""Fix #279: Spring Boot web-application-type=none -> dinleme portu application.properties'teki tek ozel port literali.

entur/anshar (log 0a282e6): `Started oejs.ServerConnector ... {0.0.0.0:8012}`, `--server.port=8301` yok sayilir."""
import pytest

from backend.services import polyglot

ANSHAR = """spring.main.sources=no.rutebanken.anshar
spring.profiles.active=in-memory-blobstore
server.shutdown=graceful
spring.main.web-application-type=none
spring.main.allow-circular-references=true
anshar.incoming.logdirectory=target/incoming
anshar.incoming.port = 8012
management.endpoints.web.exposure.include=info, health
"""


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _maven(root, props):
    _w(root, "pom.xml", "<project><parent><artifactId>spring-boot-starter-parent</artifactId></parent></project>")
    _w(root, "src/main/resources/application.properties", props)


def test_headless_spring_listens_on_custom_port(tmp_path):
    _maven(tmp_path, ANSHAR)
    assert polyglot._spring_headless_listen_port(tmp_path) == 8012
    plan = polyglot._plan(tmp_path, 8301)
    assert plan["framework"] == "java_maven" and plan["health_port"] == 8012
    assert "Fix #279" in plan["health_note"]
    assert "--server.port=8301" in plan["run"]  # komut degismez


@pytest.mark.parametrize("props", [
    "anshar.incoming.port = 8012\n",                                                          # web-application-type yok
    "spring.main.web-application-type=servlet\nanshar.incoming.port=8012\n",
    "# spring.main.web-application-type=none\nanshar.incoming.port=8012\n",                    # yorum
    "spring.main.web-application-type=none\na.port=8012\nb.port=8013\n",                      # birden cok aday
    "spring.main.web-application-type=none\nserver.port=8012\nmanagement.server.port=8013\n",  # yalniz sunucu/yonetim
    "spring.main.web-application-type=none\nspring.datasource.port=5432\nredis.port=6379\n",   # veritabani/onbellek
    "spring.main.web-application-type=none\napp.port=${PORT:8012}\n",                          # literal degil
    "spring.main.web-application-type=none\napp.port=80\n",                                    # ayricalikli port
])
def test_no_rule_when_not_certain(tmp_path, props):
    _maven(tmp_path, props)
    assert polyglot._spring_headless_listen_port(tmp_path) is None
    assert "health_port" not in polyglot._plan(tmp_path, 8301)


def test_plain_spring_project_plan_unchanged(tmp_path):
    _maven(tmp_path, "server.port=8080\nspring.application.name=x\n")
    plan = polyglot._plan(tmp_path, 8301)
    assert "health_port" not in plan and "health_note" not in plan


def test_non_spring_maven_ignores_properties(tmp_path):
    _w(tmp_path, "pom.xml", "<project></project>")
    _w(tmp_path, "src/main/resources/application.properties", ANSHAR)
    assert "health_port" not in polyglot._plan(tmp_path, 8301)
