"""Fix #271: compose services gated behind a test-only profile are neither started nor leak their env to the app."""
from pathlib import Path

from backend.services import sidecars

COMPOSE = """services:
  app:
    build: .
    environment:
      RAILS_ENV: development
  db:
    image: postgres:14.2
    environment:
      POSTGRES_DB: ${DB_NAME:-tess}
  test:
    profiles: [test]
    build: .
    environment:
      DB_HOST: test-db
      DB_USER: tess-test
      DB_PASSWORD: tess-test
  test-db:
    profiles:
      - test
    image: postgres:14.2
    environment:
      POSTGRES_USER: tess-test
      POSTGRES_PASSWORD: tess-test
"""


def _repo(tmp_path: Path, body: str = COMPOSE) -> Path:
    (tmp_path / "docker-compose.yml").write_text(body, encoding="utf-8")
    return tmp_path


def test_test_profile_database_is_not_a_sidecar(tmp_path):
    assert [s["name"] for s in sidecars.infra_services(_repo(tmp_path))] == ["db"]


def test_test_profile_credentials_do_not_reach_the_app(tmp_path):
    assert sidecars.compose_app_env(_repo(tmp_path)) == {}


def test_non_test_profiles_and_plain_services_are_unchanged(tmp_path):
    body = COMPOSE.replace("profiles: [test]", "profiles: [dev]").replace("      - test\n", "      - full\n")
    repo = _repo(tmp_path, body)
    assert [s["name"] for s in sidecars.infra_services(repo)] == ["db", "test-db"]
    assert sidecars.compose_app_env(repo)["DB_USER"] == "tess-test"


def test_mixed_profiles_are_kept(tmp_path):
    assert sidecars.is_test_only_profile({"profiles": ["test", "debug"]}) is False
    assert sidecars.is_test_only_profile({"profiles": ["CI", "test"]}) is True
    assert sidecars.is_test_only_profile({}) is False
