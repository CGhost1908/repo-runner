"""Fix #626: `docker compose -f docker-compose.yaml -f docker-compose.db.yaml` (opendatacube/datacube-ows 4c206d0)."""
import pytest

from backend.services import sidecars

MAIN = """services:
  ows:
    build: {context: .}
    image: ghcr.io/opendatacube/ows:tests
    environment:
      ODC_DEFAULT_DB_URL: ${ODC_DEFAULT_DB_URL}
      POSTGRES_USER: ${POSTGRES_USER}
      DATACUBE_OWS_CFG: ${DATACUBE_OWS_CFG}
"""
DB = """services:
  postgres:
    image: postgis/postgis:18-3.6
    hostname: postgres
    environment:
      - POSTGRES_DB=${POSTGRES_DB}
      - PGPORT=${POSTGRES_PORT}
      - POSTGRES_PASSWORD=${POSTGRES_PASSWORD}
      - POSTGRES_USER=${POSTGRES_USER}
    ports:
      - "${POSTGRES_PORT}:${POSTGRES_PORT}"
    volumes:
      - ./docker/files/create-pg-databases.sh:/docker-entrypoint-initdb.d/create-pg-databases.sh
      - type: tmpfs
        target: /var/lib/postgresql
    command: -c fsync=off -c full_page_writes=off
  ows:
    ports: ["8000:8000"]
"""
ENV = """ODC_DEFAULT_DB_URL=postgresql://opendatacubeusername:opendatacubepassword@postgres:35434/odc_postgres
POSTGRES_PORT=35434
POSTGRES_USER=opendatacubeusername
POSTGRES_PASSWORD=opendatacubepassword
POSTGRES_DB=opendatacubeusername
DATACUBE_OWS_CFG=config.ows_test_cfg.ows_cfg
"""
README = "To start ows with a pre-indexed database::\n\n  docker compose -f docker-compose.yaml -f docker-compose.db.yaml up\n"


def _repo(root, **files):
    base = {"docker-compose.yaml": MAIN, "docker-compose.db.yaml": DB, ".env": ENV, "README.rst": README, "Dockerfile": "FROM x\n",
            "docker/files/create-pg-databases.sh": "#!/bin/bash -e\n"}
    for name, text in {**base, **files}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def test_documented_database_file_gives_the_sidecar_and_its_login(tmp_path):
    repo = _repo(tmp_path)
    [pg] = sidecars.infra_services(repo)
    assert pg["name"] == "postgres" and pg["image"] == "postgis/postgis:18-3.6" and pg["port_pairs"] == [(35434, 35434)]
    assert {"POSTGRES_USER=opendatacubeusername", "POSTGRES_PASSWORD=opendatacubepassword", "PGPORT=35434"} <= set(pg["env"])
    assert pg["command"][:2] == ["-c", "fsync=off"] and pg["files"][0][1].endswith("create-pg-databases.sh")
    cmd = sidecars.join_pod(["docker", "run", "--rm", "-p", "8301:8000", "-e", "PORT=8000", "rr_datacubeows"], repo, [pg])
    assert "DATACUBE_OWS_CFG=config.ows_test_cfg.ows_cfg" in cmd
    assert any(t.startswith("ODC_DEFAULT_DB_URL=") and "@postgres:35434" in t for t in cmd)


@pytest.mark.parametrize("files", [
    {"README.rst": "docker compose up\n"},  # birlikte acildigi yazmiyor
    {"README.rst": README.replace(".db.", ".test."), "docker-compose.test.yaml": DB},
    {"README.rst": README.replace("docker-compose.db.yaml", "../db/docker-compose.db.yaml")},
], ids=["belgesiz", "test-dosyasi", "depo-disi"])
def test_undocumented_files_are_not_read(tmp_path, files):
    assert sidecars.infra_services(_repo(tmp_path, **files)) == []


def test_main_file_with_its_own_database_is_unchanged(tmp_path):
    repo = _repo(tmp_path, **{"docker-compose.yaml": MAIN + "  db:\n    image: postgres:16\n"})
    assert [s["name"] for s in sidecars.infra_services(repo)] == ["db"]
