"""Fix #282: single non-root dev compose file (deploy/, docker/) with postgres/mysql/redis is used as sidecar source."""
from pathlib import Path

from backend.services import sidecars

DEV = """services:
  db:
    image: postgres:16
    environment:
      POSTGRES_USER: devuser
      POSTGRES_PASSWORD: devpass
    ports:
      - "5433:5432"
  app:
    build: .
"""
ENV = "DATABASE_URL=postgres://u:p@localhost:5433/appdb\nOTHER=1\n"


def _repo(tmp: Path, files: dict[str, str]) -> Path:
    for rel, body in files.items():
        f = tmp / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body, encoding="utf-8")
    return tmp


def test_single_dev_compose_defines_sidecar_and_rewrites_url(tmp_path):
    repo = _repo(tmp_path, {"deploy/compose.dev.yml": DEV, ".env.example": ENV})
    svcs = sidecars.infra_services(repo)
    assert [s["name"] for s in svcs] == ["db"]
    assert svcs[0]["app_env"] == {"DATABASE_URL": "postgres://devuser:devpass@127.0.0.1:5432/appdb"}


def test_url_without_compose_credentials_keeps_its_own(tmp_path):
    dev = "services:\n  db:\n    image: mysql:8\n"
    repo = _repo(tmp_path, {"docker/docker-compose.dev.yaml": dev, ".env.example": "DATABASE_URL=mysql://a:b@h:1/x\n"})
    assert sidecars.infra_services(repo)[0]["app_env"] == {"DATABASE_URL": "mysql://a:b@127.0.0.1:3306/x"}


def test_redis_only_dev_compose_starts_without_database_url(tmp_path):
    repo = _repo(tmp_path, {"deploy/dev.yml": "services:\n  cache:\n    image: redis:7\n", ".env.example": ENV})
    svcs = sidecars.infra_services(repo)
    assert [s["name"] for s in svcs] == ["cache"] and "app_env" not in svcs[0]


def test_root_compose_present_behaviour_unchanged(tmp_path):
    repo = _repo(tmp_path, {"docker-compose.yml": "services:\n  r:\n    image: redis:7\n",
                            "deploy/compose.dev.yml": DEV, ".env.example": ENV})
    svcs = sidecars.infra_services(repo)
    assert [s["name"] for s in svcs] == ["r"] and "app_env" not in svcs[0]
    assert sidecars.dev_compose(repo) is None


def test_several_dev_candidates_behaviour_unchanged(tmp_path):
    repo = _repo(tmp_path, {"deploy/compose.dev.yml": DEV, "docker/dev.yml": DEV, ".env.example": ENV})
    assert sidecars.dev_compose(repo) is None and sidecars.infra_services(repo) == []


def test_non_dev_name_or_no_database_is_ignored(tmp_path):
    a = _repo(tmp_path / "a", {"deploy/compose.prod.yml": DEV})
    b = _repo(tmp_path / "b", {"deploy/compose.dev.yml": "services:\n  web:\n    image: nginx\n"})
    assert sidecars.infra_services(a) == [] and sidecars.infra_services(b) == []


def test_scheme_mismatch_leaves_env_alone(tmp_path):
    repo = _repo(tmp_path, {"deploy/compose.dev.yml": DEV, ".env.example": "DATABASE_URL=mysql://a:b@h:3306/x\n"})
    assert "app_env" not in sidecars.infra_services(repo)[0]
