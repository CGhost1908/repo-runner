"""Fix #443: kapsayicida kosan uygulama, compose uygulama servisinin TUM ortamini (environment + env_file) alir."""
from backend.services import sidecars

CMD = ["docker", "run", "--rm", "--name", "rr_x", "-p", "8308:3000", "-e", "PORT=3000", "-v", "C:/ws/x:/app", "-w", "/app", "ruby:3.4",
       "sh", "-c", "rails s"]
OD2 = """services:
  app: &app
    build: {context: ., dockerfile: Dockerfile}
    volumes:
      - .:/data
  dev: &dev
    <<: *app
    environment:
      - FEDORA_URL=http://fcrepo-dev:8080/fcrepo/rest
      - INGEST_LOCAL_PATH=/data/tmp/shared
      - RAILS_ENV=production
      - LD_LIBRARY_PATH=/opt/fits
      - SECRET_KEY_BASE=asdf
      - RDS_HOSTNAME=db-dev
      - VEYRA_ENV=production
    expose: [3000]
  test:
    <<: *app
    environment:
      - FEDORA_URL=http://fcrepo-test:8080/fcrepo/rest
      - ONLY_TEST=1
  db-dev:
    image: postgres:10-alpine
"""
TESS = """services:
  app:
    build: .
    image: ${PREFIX}-app
    env_file: .env
    ports: ['3000:3000']
    environment:
      RAILS_ENV: development
      RAILS_LOG_TO_STDOUT: 'true'
      LISTEN_ADDR: 127.0.0.1:9999
  db:
    image: postgres:14.2
    environment: {POSTGRES_USER: "${DB_USER}", POSTGRES_PASSWORD: "${DB_PASSWORD}"}
"""


def _env(root, compose, extra=None, cmd=CMD):
    (root / "docker-compose.yml").write_text(compose, encoding="utf-8")
    for name, text in (extra or {}).items():
        (root / name).write_text(text, encoding="utf-8")
    out = sidecars.join_pod(cmd, root, sidecars.infra_services(root))
    pairs = [b for a, b in zip(out, out[1:]) if a == "-e"]
    assert len({p.split("=", 1)[0] for p in pairs}) == len(pairs)  # her anahtar bir kez
    return dict(p.split("=", 1) for p in pairs)


def test_list_environment_with_anchors_first_service_only(tmp_path):
    env = _env(tmp_path, OD2)
    assert env["FEDORA_URL"] == "http://fcrepo-dev:8080/fcrepo/rest" and env["SECRET_KEY_BASE"] == "asdf"
    assert env["INGEST_LOCAL_PATH"] == "/app/tmp/shared"  # compose repoyu /data'ya, biz /app'e bagliyoruz
    assert env["PORT"] == "3000" and not {"RAILS_ENV", "LD_LIBRARY_PATH", "ONLY_TEST", "VEYRA_ENV"} & set(env)


def test_env_file_values_reach_the_container(tmp_path):
    env = _env(tmp_path, TESS, {".env": "PREFIX=tess\nDB_HOST=db\nDB_USER=tess\nDB_PASSWORD=password\nSOLR_URL=http://solr:8983/solr/tess\n"})
    assert (env["DB_HOST"], env["DB_USER"], env["DB_PASSWORD"]) == ("db", "tess", "password")
    assert env["SOLR_URL"] == "http://solr:8983/solr/tess" and env["LISTEN_ADDR"] == "0.0.0.0:3000"


def test_explicit_values_are_not_overridden(tmp_path):
    cmd = [*CMD[:5], "-e", "DB_USER=mine", *CMD[5:]]
    assert _env(tmp_path, TESS, {".env": "DB_USER=tess\n"}, cmd)["DB_USER"] == "mine"
