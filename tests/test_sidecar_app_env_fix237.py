"""Fix #237: connection env of the compose app service is forwarded to a containerized app that joins the pod."""
from pathlib import Path

from backend.services import sidecars

COMPOSE = """services:
  db:
    image: postgres:18
    environment:
      POSTGRES_PASSWORD: password
  web:
    build: .
    environment:
      DATABASE_HOST: db
      DATABASE_USERNAME: postgres
      DATABASE_PASSWORD: ${DB_PW:-password}
      REDIS_URL: redis://redis:6379/0
      RAILS_ENV: development
      SECRET_THING: ${UNSET_ANYWHERE}
      DATABASE_POOL: ${UNSET_TOO}
"""
CMD = ["docker", "run", "--rm", "--name", "rr_x", "-p", "8301:8301", "-e", "PORT=8301", "ruby:3.3", "sh", "-c", "x"]


def _repo(tmp_path: Path, body: str = COMPOSE) -> Path:
    (tmp_path / "docker-compose.yml").write_text(body, encoding="utf-8")
    return tmp_path


def test_only_connection_keys_with_resolvable_values_are_collected(tmp_path):
    assert sidecars.compose_app_env(_repo(tmp_path)) == {
        "DATABASE_HOST": "db", "DATABASE_USERNAME": "postgres", "DATABASE_PASSWORD": "password",
        "REDIS_URL": "redis://redis:6379/0"}


def test_join_pod_adds_env_before_image_and_keeps_explicit_env(tmp_path):
    repo = _repo(tmp_path)
    cmd = CMD[:7] + ["-e", "DATABASE_HOST=mine"] + CMD[7:]
    out = sidecars.join_pod(cmd, repo, [])
    assert "DATABASE_HOST=mine" in out and "DATABASE_HOST=db" not in out
    assert "DATABASE_USERNAME=postgres" in out and out.index("DATABASE_USERNAME=postgres") < out.index("ruby:3.3")


def test_without_compose_app_env_join_pod_is_unchanged(tmp_path):
    repo = _repo(tmp_path, "services:\n  db:\n    image: postgres:18\n")
    out = sidecars.join_pod(CMD, repo, [])
    assert out == CMD[:2] + ["--network", f"container:{sidecars.pod_name(repo)}"] + [t for t in CMD[2:] if t not in ("-p", "8301:8301")]
