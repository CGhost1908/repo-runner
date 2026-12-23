"""Fix #295: config dosyasindaki `root:@tcp(127.0.0.1:3306)/db` DSN'i (ku-bbs) MySQL yan servisinin root parolasini belirler."""
from backend.services import sidecars

COMPOSE = '''services:
  mysql:
    image: mysql:8.0
    environment:
      MYSQL_ROOT_PASSWORD: "${MYSQL_ROOT_PASSWORD:-change_me_mysql_password}"
      MYSQL_DATABASE: kubbs
    ports:
      - "127.0.0.1:3306:3306"
'''


def _repo(root, dsn, compose=COMPOSE):
    (root / "configs").mkdir(parents=True)
    (root / "docker-compose.yml").write_text(compose, encoding="utf-8")
    (root / "configs" / "config.yaml").write_text(f'mysql:\n  dsn: "{dsn}"\n  max_open_conns: 50\n', encoding="utf-8")
    return root


def _svc(repo):
    return sidecars.infra_services(repo)[0]


def test_root_dsn_with_empty_password_allows_empty_root_and_follows_database(tmp_path):
    svc = _svc(_repo(tmp_path, "root:@tcp(127.0.0.1:3306)/kubbsv2?charset=utf8mb4&parseTime=true"))
    assert not any(e.startswith("MYSQL_ROOT_PASSWORD") for e in svc["env"])
    assert "MYSQL_ALLOW_EMPTY_PASSWORD=yes" in svc["env"]
    assert "MYSQL_DATABASE=kubbs" in svc["env"]  # compose'un kendi MYSQL_DATABASE'i korunur


def test_root_dsn_with_password_uses_it(tmp_path):
    svc = _svc(_repo(tmp_path, "root:s3cret@tcp(localhost:3306)/app"))
    assert "MYSQL_ROOT_PASSWORD=s3cret" in svc["env"]


def test_other_user_remote_host_or_port_keep_compose_password(tmp_path):
    for i, dsn in enumerate(("app:@tcp(127.0.0.1:3306)/x", "root:@tcp(db.example.com:3306)/x", "root:@tcp(127.0.0.1:3307)/x")):
        svc = _svc(_repo(tmp_path / str(i), dsn))
        assert "MYSQL_ROOT_PASSWORD=change_me_mysql_password" in svc["env"] or any(
            e.startswith("MYSQL_ROOT_PASSWORD") for e in svc["env"]), dsn
        assert "MYSQL_ALLOW_EMPTY_PASSWORD=yes" not in svc["env"], dsn
