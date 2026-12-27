"""Fix #481: uygulamanin baglanti ayari adina degil DEGERINE gore (yan servisi gosteriyor mu) tasinir."""
from types import SimpleNamespace

from backend.services import compose_details, sidecars

KUBBS = '''services:
  mysql:
    image: mysql:8.0
    environment:
      MYSQL_ROOT_PASSWORD: "${MYSQL_ROOT_PASSWORD:-change_me_mysql_password}"
      MYSQL_DATABASE: kubbs
  redis:
    image: redis:7-alpine
  app:
    build: .
    environment:
      KUBBS_SERVER_MODE: release
      KUBBS_MYSQL_DSN: "root:${MYSQL_ROOT_PASSWORD:-change_me_mysql_password}@tcp(mysql:3306)/kubbs?charset=utf8mb4&parseTime=true&loc=Local"
      KUBBS_REDIS_ADDR: "redis:6379"
      KUBBS_REDIS_PASSWORD: "${REDIS_PASSWORD:-change_me_redis_password}"
'''
OPENRES = '''services:
  db:
    container_name: postgres
    image: postgres:alpine
    environment: {POSTGRES_DB: Reservation, POSTGRES_USER: reservation, POSTGRES_PASSWORD: Admin888}
  redis:
    image: redis:alpine
  reservation:
    build: .
    environment:
      - 'Reservation_Logging__Default=Information'
      - 'Reservation_AppSettings__DbType=Npgsql'
      - 'Reservation_ConnectionStrings__Reservation=server=db;database=Reservation;uid=reservation;pwd=Admin888;'
      - 'Reservation_ConnectionStrings__Redis=redis'
      - 'Reservation_OTEL_EXPORTER_OTLP_ENDPOINT=http://aspire-dashboard:18889'
'''


def _repo(tmp_path, text):
    (tmp_path / "docker-compose.yml").write_text(text, encoding="utf-8")
    return tmp_path


def test_prefixed_dsn_reaches_the_container_and_unrelated_keys_do_not(tmp_path):
    env = sidecars.compose_app_env(_repo(tmp_path, KUBBS))
    assert env["KUBBS_MYSQL_DSN"].startswith("root:change_me_mysql_password@tcp(mysql:3306)/kubbs")
    assert env["KUBBS_REDIS_ADDR"] == "redis:6379" and env["KUBBS_REDIS_PASSWORD"] == "change_me_redis_password"
    assert "KUBBS_SERVER_MODE" not in env
    cmd = sidecars.join_pod(["docker", "run", "-p", "8308:8080", "golang:1"], tmp_path, sidecars.infra_services(tmp_path))
    assert any(a.startswith("KUBBS_MYSQL_DSN=") for a in cmd)


def test_compose_login_beats_the_config_file_login(tmp_path):
    """Gunluk (4dde2e7): `Error 1049 (42000): Unknown database 'kubbsv2'` - yan servis config'in parolasini, compose'un DB adini aldi."""
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "config.yaml").write_text('mysql:\n  dsn: "root:@tcp(127.0.0.1:3306)/kubbsv2?charset=utf8mb4"\n', encoding="utf-8")
    mysql = sidecars.infra_services(_repo(tmp_path, KUBBS))[0]
    assert "MYSQL_ROOT_PASSWORD=change_me_mysql_password" in mysql["env"] and "MYSQL_DATABASE=kubbs" in mysql["env"]
    assert mysql["auth_defaults"] == []


def test_dotnet_connection_strings_and_db_type(tmp_path):
    env = sidecars.compose_app_env(_repo(tmp_path, OPENRES))
    assert set(env) == {"Reservation_AppSettings__DbType", "Reservation_ConnectionStrings__Reservation",
                        "Reservation_ConnectionStrings__Redis"}


def test_container_name_is_resolvable_inside_the_pod(monkeypatch, tmp_path):
    infra = sidecars.infra_services(_repo(tmp_path, OPENRES))
    assert infra[0]["aliases"] == ["postgres"]
    calls = []
    monkeypatch.setattr(sidecars, "_docker", lambda args, timeout=0: calls.append(args) or SimpleNamespace(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(sidecars, "_wait_in_pod", lambda *a: True)
    sidecars.start_pod(tmp_path, infra, [(8080, 8080)])
    pod = next(c for c in calls if "infinity" in c)
    assert "postgres:127.0.0.1" in pod and "db:127.0.0.1" in pod


def test_service_without_a_sidecar_link_gives_nothing_new():
    env = {"APP_DB_KIND": "sqlite", "API": "http://api:80", "X": "mydb:1"}
    assert compose_details.linked_env(env, ["db"]) == {}
    assert not compose_details.points_at("/var/lib/db", ["db"]) and compose_details.points_at("tcp(db:3306)", ["db"])


def test_paths_are_not_forwarded_as_siblings():
    env = {"APP_DSN": "postgres://u:p@db/x", "APP_DB_PASSWORD_FILE": "/run/secrets/pw", "APP_DB_USER": "u"}
    assert set(compose_details.linked_env(env, ["db"])) == {"APP_DSN", "APP_DB_USER"}
