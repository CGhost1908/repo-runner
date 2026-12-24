"""Fix #486: tek compose dosyasi `docker-compose.deps.yml`, `dev.docker-compose.yml`, `infra/...` gibi bir adda/yerde olabilir."""
import pytest

from backend.services import env_loopback_sidecar, sidecars

DB = "services:\n  db:\n    image: postgres:16\n    environment: {POSTGRES_PASSWORD: x}\n    ports: ['5432:5432']\n"
# booklore-app/booklore dev.docker-compose.yml
BOOKLORE = '''services:
  backend:
    image: gradle:9.3.1-jdk25-alpine
    environment:
      - DATABASE_URL=jdbc:mariadb://backend_db:3306/booklore
      - DATABASE_USERNAME=booklore
      - DATABASE_PASSWORD=booklore
      - REMOTE_DEBUG_ENABLED=true
  backend_db:
    image: mariadb:11.4
    container_name: backend_db
    environment:
      - MYSQL_ROOT_PASSWORD=booklore
      - MYSQL_DATABASE=booklore
      - MYSQL_USER=booklore
      - MYSQL_PASSWORD=booklore
    ports:
      - "${DB_PORT:-3366}:3306"
'''
LDAP = '''services:
  go-ldap-admin:
    image: docker.cnb.cool/opsre/go-ldap-admin
    environment: {WAIT_HOSTS: "openldap:389"}
  openldap:
    image: docker.cnb.cool/znb/images/openldap:1.4.1
    environment: {LDAP_DOMAIN: eryajf.net, LDAP_ADMIN_PASSWORD: "123456"}
    command: [ '--copy-service' ]
    ports: ["389:389"]
'''


def _write(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("rel", [
    "docker-compose.deps.yml", "docker-compose.infra.yaml", "compose.services.yml", "docker-compose-dependencies.yml",
    "docker-compose.dev.yml", "dev.docker-compose.yml", "infra/docker-compose.yml", "docs/docker-compose/docker-compose.yaml",
    ".docker/compose.yml"])
def test_single_file_is_read_like_a_root_compose(tmp_path, rel):
    _write(tmp_path, rel, DB)
    assert [s["name"] for s in sidecars.infra_services(tmp_path)] == ["db"]
    assert env_loopback_sidecar.has_compose(tmp_path)


@pytest.mark.parametrize("rel", ["docker-compose.prod.yml", "docker-compose.test.yml", "tests/docker-compose.yml",
                                 "examples/docker-compose.yml", "docker-compose.override.yml"])
def test_other_files_are_not_used(tmp_path, rel):
    _write(tmp_path, rel, DB)
    assert sidecars.dev_compose(tmp_path) is None


def test_ambiguity_and_a_standard_root_file_keep_the_old_behaviour(tmp_path):
    _write(tmp_path, "docker-compose.deps.yml", DB)
    _write(tmp_path, "docker-compose.dev.yml", DB)
    assert sidecars.dev_compose(tmp_path) is None
    _write(tmp_path, "docker-compose.yml", "services: {}\n")
    assert sidecars.dev_compose(tmp_path) is None and sidecars.infra_services(tmp_path) == []


def test_file_without_infrastructure_is_skipped(tmp_path):
    _write(tmp_path, "docker-compose.dev.yml", "services:\n  web:\n    build: .\n")
    _write(tmp_path, "docker-compose.deps.yml", DB)
    assert sidecars.dev_compose(tmp_path).name == "docker-compose.deps.yml"


def test_app_container_gets_the_login_from_the_dev_file(tmp_path):
    _write(tmp_path, "dev.docker-compose.yml", BOOKLORE)
    infra = sidecars.infra_services(tmp_path)
    assert [s["name"] for s in infra] == ["backend_db"] and "MYSQL_PASSWORD=booklore" in infra[0]["env"]
    assert sidecars.compose_app_env(tmp_path) == {"DATABASE_URL": "jdbc:mariadb://backend_db:3306/booklore",
                                                  "DATABASE_USERNAME": "booklore", "DATABASE_PASSWORD": "booklore"}


def test_ldap_directory_is_a_sidecar(tmp_path):
    _write(tmp_path, "docs/docker-compose/docker-compose.yaml", LDAP)
    (svc,) = sidecars.infra_services(tmp_path)
    assert svc["image"].endswith("openldap:1.4.1") and svc["port_pairs"] == [(389, 389)] and svc["command"] == ["--copy-service"]
    assert not sidecars._is_infra_image("phpldapadmin")
