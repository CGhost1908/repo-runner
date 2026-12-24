"""Fix #487: ayar dosyasindaki yerel MySQL/Redis/PostgreSQL adresinden yan servis (compose'suz depo)."""
import pytest

from backend.services import sidecars

# MQEnergy/go-skeleton configs/config.dev.yaml kesiti
SKELETON = """database:
  mysql:
    enabled: true
    sources:
      default:
        prefix: "cn_"
        master: 'root:123456@tcp(127.0.0.1:3306)/go_skeleton?charset=utf8mb4&parseTime=True&loc=Local'
        slave:
          - 'root:123456@tcp(127.0.0.1:3306)/go_skeleton?charset=utf8mb4&parseTime=True&loc=Local'
  mongo:
    enable: false
    uri:
redis:
  enabled: true
  host: '127.0.0.1'
  port: '6379'
  password: '123456'
amqp:
  enabled: false
  host: '127.0.0.1'
"""
GOMOD = "module x\nrequire (\n\tgorm.io/driver/mysql v1.5.6\n\tgithub.com/redis/go-redis/v9 v9.5.1\n\tgorm.io/driver/postgres v1.5.0\n)\n"


def _repo(tmp_path, text, name="config.dev.yaml", gomod=GOMOD):
    (tmp_path / "configs").mkdir(exist_ok=True)
    (tmp_path / "configs" / name).write_text(text, encoding="utf-8")
    (tmp_path / "go.mod").write_text(gomod, encoding="utf-8")
    return tmp_path


def _names(repo):
    return [s["name"] for s in sidecars.infra_services(repo)]


def test_go_skeleton_gets_mysql_and_redis_with_the_files_own_login(tmp_path):
    repo = _repo(tmp_path, SKELETON)
    (repo / "database").mkdir()
    (repo / "database" / "go_skeleton.sql").write_text("CREATE TABLE t(id int);", encoding="utf-8")
    (repo / "configs" / "config.prod.yaml").write_text(SKELETON.replace("127.0.0.1", "10.0.0.9"), encoding="utf-8")
    mysql, redis = sidecars.infra_services(repo)
    assert set(mysql["env"]) == {"MYSQL_ROOT_PASSWORD=123456", "MYSQL_DATABASE=go_skeleton"} and mysql["port_pairs"] == [(3306, 3306)]
    assert mysql["files"][0][1] == "/docker-entrypoint-initdb.d/go_skeleton.sql"
    assert redis["command"] == ["redis-server", "--requirepass", "123456"]


@pytest.mark.parametrize("old,new,left", [
    ("slave:\n          - 'root:123456@tcp(127.0.0.1:3306)", "slave:\n          - 'root:123456@tcp(db.example.com:3306)", ["redis"]),
    ("enabled: true\n  host", "enabled: false\n  host", ["mysql"]),
    ("port: '6379'", "port: '6380'", ["mysql"])])
def test_remote_disabled_or_other_port_is_not_started(tmp_path, old, new, left):
    assert old in SKELETON
    assert _names(_repo(tmp_path, SKELETON.replace(old, new))) == left


def test_client_library_must_be_a_dependency(tmp_path):
    assert _names(_repo(tmp_path, SKELETON, gomod="module x\n")) == []


def test_sqlite_driver_wins_over_an_unused_mysql_section(tmp_path):
    """opsre/go-ldap-admin config.yml: driver sqlite3, mysql bolumu yalniz secenek."""
    text = "database:\n  driver: sqlite3\nmysql:\n  username: root\n  password: 123456\n  database: go_ldap_admin\n  host: localhost\n  port: 3306\n"
    assert _names(_repo(tmp_path, text, "config.yml")) == []


def test_postgres_section_and_keyword_dsn(tmp_path):
    text = "db:\n  dsn: host=localhost user=app password=secret dbname=shop port=5432 sslmode=disable\n"
    (svc,) = sidecars.infra_services(_repo(tmp_path, text, "config.yaml"))
    assert set(svc["env"]) == {"POSTGRES_USER=app", "POSTGRES_PASSWORD=secret", "POSTGRES_DB=shop"}


def test_compose_or_production_file_means_no_change(tmp_path):
    repo = _repo(tmp_path, SKELETON, "config.prod.yaml")
    assert _names(repo) == []
    _repo(tmp_path, SKELETON)
    (repo / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    assert _names(repo) == []


def test_parent_compose_decides_for_a_sub_folder(tmp_path):
    """Alt klasordeki ayar dosyasi, ust klasordeki compose'un veritabanini golgelememeli."""
    (tmp_path / ".git").mkdir()
    (tmp_path / "docker-compose.yml").write_text("services:\n  db: {image: 'mysql:8'}\n", encoding="utf-8")
    (tmp_path / "server").mkdir()
    assert _names(_repo(tmp_path / "server", SKELETON)) == [] and _names(tmp_path) == ["db"]
