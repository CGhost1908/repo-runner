"""Fix #464: compose `extends:`; Fix #465: container_name da ag adidir. Kanit: letsrevel/revel-backend compose.yaml +
docker-compose-base.yml ve code4romania/redirectioneaza docker-compose.yml + docker-compose.base.yml (gercek bicim)."""
import pytest

from backend.services import sidecars

REVEL = """services:
  redis:
    extends: {service: redis, file: docker-compose-base.yml}
  postgres:
    extends:
      service: postgres
      file: docker-compose-base.yml
  mailpit:
    image: axllent/mailpit:latest
    ports: ["127.0.0.1:1025:1025"]
"""
REVEL_BASE = """services:
  redis:
    image: redis:7-alpine
    container_name: shared_redis
    ports: ["127.0.0.1:6379:6379"]
  minio:
    image: docker.io/bitnami/minio:2024
    ports: ["9000:9000"]
  postgres:
    image: 'postgis/postgis:15-3.3'
    environment:
      POSTGRES_USER: ${DB_USER}
      POSTGRES_PASSWORD: ${DB_PASSWORD}
      POSTGRES_DB: ${DB_NAME}
    ports: ["127.0.0.1:5432:5432"]
"""
RED = """services:
  webapp_psql:
    extends: {file: docker-compose.base.yml, service: redirect_dev_base}
    environment: ["DATABASE_HOST=redirect_db_dev", "DATABASE_PORT=5432"]
    depends_on: [db_psql_dev]
  db_psql_dev:
    extends: {file: docker-compose.base.yml, service: db_base_psql}
"""
RED_BASE = """services:
  redirect_dev_base:
    extends: {service: redirect_base}
    build: {context: .}
  redirect_base:
    env_file: [.env]
    environment: ["PYTHONUNBUFFERED=1"]
  db_base:
    container_name: redirect_db_dev
    env_file: [.env]
  db_base_psql:
    extends: {service: db_base}
    image: postgres:16.10
    environment: {POSTGRES_DB: "${DATABASE_NAME}", POSTGRES_USER: "${DATABASE_USER}", POSTGRES_PASSWORD: "${DATABASE_PASSWORD}"}
    ports: ["${DATABASE_PORT:-5432}:5432"]
"""
RED_ENV = 'DATABASE_NAME=redirect\nDATABASE_USER=user\nDATABASE_PASSWORD=password\nDATABASE_HOST=db\nDATABASE_PORT=5432\n'


def test_revel_databases_come_from_the_base_file(tmp_path):
    (tmp_path / "compose.yaml").write_text(REVEL, encoding="utf-8")
    (tmp_path / "docker-compose-base.yml").write_text(REVEL_BASE, encoding="utf-8")
    (tmp_path / ".env.example").write_text("DB_USER=revel\nDB_PASSWORD=db-password\nDB_NAME=revel\n", encoding="utf-8")
    infra = {s["name"]: s for s in sidecars.infra_services(tmp_path)}
    assert {"redis", "postgres"} <= set(infra) and "minio" not in infra       # genisletilmeyen servis baslatilmaz
    assert "POSTGRES_USER=revel" in infra["postgres"]["env"] and infra["postgres"]["port_pairs"] == [(5432, 5432)]


def _red(tmp_path):
    (tmp_path / "docker-compose.yml").write_text(RED, encoding="utf-8")
    (tmp_path / "docker-compose.base.yml").write_text(RED_BASE, encoding="utf-8")
    (tmp_path / ".env.example").write_text(RED_ENV, encoding="utf-8")
    return tmp_path


def test_redirectioneaza_native_app_reaches_the_container_name(tmp_path):
    repo = _red(tmp_path)
    db = next(s for s in sidecars.infra_services(repo) if s["name"] == "db_psql_dev")
    assert "POSTGRES_PASSWORD=password" in db["env"] and db["aliases"] == ["redirect_db_dev"]
    assert sidecars.compose_app_host_env(repo, [db], [repo / ".env.example"]) == {"DATABASE_HOST": "127.0.0.1"}


@pytest.mark.parametrize("own", ["localhost", "10.0.0.5", "db.example.org"])
def test_reachable_own_host_is_kept(tmp_path, own):
    repo = _red(tmp_path)
    (repo / ".env").write_text(f"DATABASE_HOST={own}\n", encoding="utf-8")
    db = next(s for s in sidecars.infra_services(repo) if s["name"] == "db_psql_dev")
    assert sidecars.compose_app_host_env(repo, [db], [repo / ".env"]) == {}


def test_cycles_missing_and_outside_files_are_harmless(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    (tmp_path / "evil.yml").write_text("services: {db: {image: postgres:16}}", encoding="utf-8")
    (repo / "compose.yml").write_text(
        "services:\n  a: {extends: b}\n  b: {extends: {service: a}}\n  c: {extends: {service: db, file: ../evil.yml}}\n"
        "  d: {extends: {service: x, file: yok.yml}}\n", encoding="utf-8")
    assert sidecars.infra_services(repo) == []
