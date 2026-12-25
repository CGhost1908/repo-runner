"""Fix #812: Spring Boot ayar dosyasindaki yerel veritabani yan servis olarak acilir (cezarykluczynski/stapi)."""
import pytest

from backend.services import sidecars
from backend.services.spring_loopback_sidecar import services

STAPI = """server.port=8686
spring.profiles.active=default,stapi-custom
spring.datasource.url=jdbc:postgresql://localhost/stapi
spring.datasource.hikari.username=postgres
spring.datasource.hikari.password=postgres
spring.datasource.hikari.schema=stapi
spring.liquibase.default-schema=stapi
"""


def _repo(tmp_path, text, name="application.properties"):
    (tmp_path / "pom.xml").write_text("<project/>", encoding="utf-8")
    folder = tmp_path / "src" / "main" / "resources"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")
    return folder


def test_declared_login_and_schema(tmp_path):
    _repo(tmp_path, STAPI)
    entry, = services(tmp_path, [])
    assert entry["image"].startswith("postgres:") and entry["port_pairs"] == [(5432, 5432)]
    assert entry["env"] == ["POSTGRES_USER=postgres", "POSTGRES_PASSWORD=postgres", "POSTGRES_DB=stapi"]
    source, target = entry["files"][0]
    assert target == "/docker-entrypoint-initdb.d/schema-stapi.sql"
    assert source.read_text(encoding="utf-8") == 'CREATE SCHEMA IF NOT EXISTS "stapi";\n'


def test_infra_services_includes_it(tmp_path):
    _repo(tmp_path, STAPI)
    assert [s["name"] for s in sidecars.infra_services(tmp_path)] == ["postgres"]


def test_yaml_with_defaults_and_active_profile(tmp_path):
    folder = _repo(tmp_path, "spring:\n  profiles:\n    active: ${PROFILE:dev}\n  datasource:\n    url: jdbc:mysql://prod.example.com/x\n",
                   "application.yml")
    (folder / "application-dev.yml").write_text(
        "spring:\n  datasource:\n    url: jdbc:mysql://${DB_HOST:localhost}:3306/shop?useSSL=false\n    username: ${DB_USER:root}\n"
        "    password: ${DB_PASS:secret}\n", encoding="utf-8")
    entry, = services(tmp_path, [])
    assert entry["env"] == ["MYSQL_DATABASE=shop", "MYSQL_ROOT_PASSWORD=secret"] and "files" not in entry


@pytest.mark.parametrize("old, new", [
    ("localhost/stapi", "db.example.com/stapi"),
    ("localhost/stapi", "localhost:6543/stapi"),
    ("localhost/stapi", "${DB_HOST}/stapi"),
    ("jdbc:postgresql://localhost/stapi", "jdbc:h2:mem:stapi"),
    ("password=postgres", "password=${DB_PASSWORD}"),
])
def test_silent_when_not_certain(tmp_path, old, new):
    _repo(tmp_path, STAPI.replace(old, new))
    assert services(tmp_path, []) == []


def test_silent_with_compose_or_existing_database(tmp_path):
    _repo(tmp_path, STAPI)
    assert services(tmp_path, [{"image": "postgres:16"}]) == []
    (tmp_path / "docker-compose.yml").write_text("services:\n  db:\n    image: postgres:16\n", encoding="utf-8")
    assert services(tmp_path, []) == []
