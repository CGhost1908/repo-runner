"""Fix #442: `compose.mysql.yml` gibi varyant adli kok compose ve `build:` ile kurulan (FROM mariadb) veritabani yan servis olur."""
from backend.services import sidecars
from backend.services.missing_env_retry import apply, plan_retry

# katayama8000/axum-ddd-rust (compose.mysql.yml, compose.tidb.yml, Docker/mysql/Dockerfile)
MYSQL = """services:
  server:
    build:
      context: ./Docker/server
      dockerfile: Dockerfile
    environment:
      MYSQL_HOST: db
      MYSQL_USER: myuser
  db:
    build:
      context: ./Docker/mysql
      dockerfile: Dockerfile
    environment:
      MYSQL_ROOT_PASSWORD: password
      MYSQL_DATABASE: mydatabase
      MYSQL_USER: myuser
      MYSQL_PASSWORD: mypassword
    ports:
      - "3309:3306"
"""
TIDB = """services:
  server:
    build:
      context: ./Docker/server
  tidb:
    build:
      context: ./Docker/tidb
    ports:
      - "4000:4000"
"""


def _repo(root, files):
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


AXUM = {"compose.mysql.yml": MYSQL, "compose.tidb.yml": TIDB, "Docker/mysql/Dockerfile": "FROM mariadb:latest\nRUN apt-get update -y",
        "Docker/tidb/Dockerfile": "FROM pingcap/tidb:latest\n", "Docker/server/Dockerfile": "FROM rust:1\n",
        ".env.mysql.dist": "MYSQL_HOST=db\nMYSQL_USER=myuser\nMYSQL_PASSWORD=mypassword\nMYSQL_NAME=mydatabase\nMYSQL_PORT=3306"}


def test_variant_compose_with_built_database(tmp_path):
    infra = sidecars.infra_services(_repo(tmp_path, AXUM))
    assert [(s["name"], s["image"], s["port_pairs"]) for s in infra] == [("db", "mariadb:latest", [(3309, 3306)])]
    assert "MYSQL_PASSWORD=mypassword" in infra[0]["env"]


def test_missing_env_retry_points_at_that_sidecar(tmp_path):
    repo, run = _repo(tmp_path, AXUM), {}
    plan_retry(run, ["MYSQL_USER must be set: NotPresent"], {"run_command": "cargo run"}, repo, repo)
    _, env = apply(run, ["cargo", "run"], {}, sidecars.infra_services(repo), 8315)
    assert (env["MYSQL_HOST"], env["MYSQL_PORT"]) == ("127.0.0.1", "3309")


def test_standard_compose_wins_and_ambiguity_changes_nothing(tmp_path):
    db = "services:\n  {n}:\n    image: postgres:16\n"
    assert sidecars.infra_services(_repo(tmp_path / "a", {"compose.yml": db.format(n="x"), "compose.pg.yml": db.format(n="y")}))[0]["name"] == "x"
    assert sidecars.infra_services(_repo(tmp_path / "b", {"compose.a.yml": db.format(n="x"), "compose.b.yml": db.format(n="y")})) == []
    assert sidecars.infra_services(_repo(tmp_path / "c", {"compose.test.yml": db.format(n="x")})) == []


def test_built_service_with_multi_stage_or_missing_dockerfile(tmp_path):
    y = "services:\n  db:\n    build: ./db\n  gone:\n    build: ./nope\n"
    files = {"compose.yml": y, "db/Dockerfile": "FROM alpine AS x\nRUN true\nFROM --platform=linux/amd64 postgres:16-alpine AS final\n"}
    assert [s["image"] for s in sidecars.infra_services(_repo(tmp_path, files))] == ["postgres:16-alpine"]
