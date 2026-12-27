"""Fix #520: compose'taki Apache Solr da atilabilir yan servistir (ElixirTeSS/TeSS: ana sayfa Solr sorgusu yapar)."""
from backend.services import missing_env_retry, sidecars

# ElixirTeSS/TeSS docker-compose.yml ve env.sample kesitleri
COMPOSE = """services:
  app:
    build: {context: .}
    env_file: .env
    depends_on: [db, solr, redis]
    ports: ['3000:3000']
    volumes: ['.:/code']
  db:
    image: postgres:14.2
    env_file: .env
    environment:
      POSTGRES_DB: ${DB_NAME}
      POSTGRES_USER: ${DB_USER}
      POSTGRES_PASSWORD: ${DB_PASSWORD}
  solr:
    container_name: ${PREFIX}-solr
    image: solr:8
    volumes:
      - solr-data:/var/solr
      - ./solr:/opt/solr/server/solr/configsets/development
    command:
      - solr-precreate
      - tess
      - /opt/solr/server/solr/configsets/development
    ports:
      - '8984:8983'
volumes: {solr-data: }
"""
ENV = """PREFIX=tess
DB_HOST=db
DB_NAME=tess
DB_USER=tess
DB_PASSWORD=password
SOLR_URL=http://solr:8983/solr/tess
"""


def _repo(tmp_path):
    (tmp_path / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
    (tmp_path / ".env").write_text(ENV, encoding="utf-8")
    (tmp_path / "solr" / "conf").mkdir(parents=True)
    (tmp_path / "solr" / "conf" / "schema.xml").write_text("<schema/>", encoding="utf-8")
    return tmp_path


def test_solr_runs_with_the_repos_core_and_config(tmp_path):
    solr = next(s for s in sidecars.infra_services(_repo(tmp_path)) if s["name"] == "solr")
    assert solr["image"] == "solr:8"
    assert solr["command"] == ["solr-precreate", "tess", "/opt/solr/server/solr/configsets/development"]
    assert solr["port_pairs"] == [(8984, 8983)]
    assert [t for _, t in solr["files"]] == ["/opt/solr/server/solr/configsets/development/conf/schema.xml"]


def test_the_app_container_is_given_the_solr_address_and_database_login(tmp_path):
    cmd = ["docker", "run", "--rm", "-p", "8308:8308", "-w", "/app", "ruby:3.4.13", "sh", "-c", "rails s"]
    repo = _repo(tmp_path)
    joined = sidecars.join_pod(cmd, repo, sidecars.infra_services(repo))
    assert "SOLR_URL=http://solr:8983/solr/tess" in joined and "DB_USER=tess" in joined
    assert missing_env_retry.container_app_env(repo, cmd)["SOLR_URL"].endswith("/solr/tess")


def test_portless_solr_uses_its_known_port_and_exporter_is_not_a_sidecar(tmp_path):
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n  s: {image: 'solr:9'}\n  m: {image: 'solr-exporter:9'}\n", encoding="utf-8")
    assert [(s["name"], s["ports"]) for s in sidecars.infra_services(tmp_path)] == [("s", [8983])]
