"""Fix #573: gizli dosyasi yan serviste olmayan `*_FILE` ayari veritabanini acilista dusurmesin (openwaka 4c206d0:
`docker-entrypoint.sh: line 21: /run/waka-secrets/postgres-password: No such file or directory`)."""
from backend.services import sidecars


def _repo(tmp_path, name, text):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return tmp_path


OPENWAKA = """services:
  init: {build: .., command: [init], volumes: ["secrets:/run/waka-secrets"]}
  db:
    image: postgres:16-alpine
    environment:
      POSTGRES_USER: waka
      POSTGRES_DB: waka
      POSTGRES_PASSWORD_FILE: /run/waka-secrets/postgres-password
    volumes: ["db_data:/var/lib/postgresql/data", "secrets:/run/waka-secrets:ro"]
volumes: {secrets: , db_data: }
"""


def test_postgres_opens_without_the_generated_secret(tmp_path):
    db = sidecars.infra_services(_repo(tmp_path, "docker/docker-compose.yaml", OPENWAKA))[0]
    assert db["env"] == ["POSTGRES_USER=waka", "POSTGRES_DB=waka", "POSTGRES_HOST_AUTH_METHOD=trust"]


def test_mysql_with_compose_secrets(tmp_path):
    db = sidecars.infra_services(_repo(tmp_path, "compose.yml", """services:
  db:
    image: mysql:8
    environment: ["MYSQL_ROOT_PASSWORD_FILE=/run/secrets/root", "MYSQL_DATABASE=app"]
    secrets: [root]
secrets: {root: {external: true}}
"""))[0]
    assert db["env"] == ["MYSQL_DATABASE=app", "MYSQL_ALLOW_EMPTY_PASSWORD=yes"]


def test_a_file_copied_from_the_repo_keeps_its_setting(tmp_path):
    _repo(tmp_path, "pw.txt", "x")
    db = sidecars.infra_services(_repo(tmp_path, "compose.yml", """services:
  db:
    image: postgres:16
    environment: {POSTGRES_PASSWORD_FILE: /etc/pw.txt}
    volumes: ["./pw.txt:/etc/pw.txt:ro"]
"""))[0]
    assert "POSTGRES_PASSWORD_FILE=/etc/pw.txt" in db["env"]
