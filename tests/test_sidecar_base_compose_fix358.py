"""Fix #358: only a base compose file under deploy/ defines the database (the *dev* file is a build overlay)."""
from backend.services import sidecars

BASE = """x-url: &url "postgres://rim:${POSTGRES_PASSWORD:?set it}@postgres:5432/rim"
services:
  postgres:
    image: postgres:17-alpine
    environment:
      POSTGRES_USER: rim
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?set it}
  rim:
    image: ghcr.io/example/app:latest
    environment:
      DATABASE_URL: *url
  caddy:
    image: caddy:2
"""
OVERLAY = "services:\n  rim:\n    build:\n      context: ..\n"
DEV_WITH_DB = "services:\n  db:\n    image: postgres:16\n"


def _repo(tmp_path, files):
    d = tmp_path / "deploy"
    d.mkdir()
    for name, text in files.items():
        (d / name).write_text(text, encoding="utf-8")
    return tmp_path


def test_base_file_is_used_when_dev_file_is_only_an_overlay(tmp_path):
    repo = _repo(tmp_path, {"compose.yml": BASE, "compose.dev.yml": OVERLAY, ".env.example": "POSTGRES_PASSWORD=\n"})
    assert sidecars.dev_compose(repo).name == "compose.yml"
    infra = sidecars.infra_services(repo)
    assert [s["name"] for s in infra] == ["postgres"]
    assert sidecars.compose_app_env(repo) == {"DATABASE_URL": "postgres://rim:@postgres:5432/rim"}
    assert sidecars.compose_app_host_env(repo, infra, [])["DATABASE_URL"] == "postgres://rim:@127.0.0.1:5432/rim"


def test_dev_file_with_database_still_wins_and_app_env_is_unchanged(tmp_path):
    """Fix #282 behaviour: the dev file with a DB is picked; compose_app_env keeps ignoring non-root compose files."""
    repo = _repo(tmp_path, {"compose.yml": BASE, "compose.dev.yml": DEV_WITH_DB})
    assert sidecars.dev_compose(repo).name == "compose.dev.yml"
    assert sidecars.compose_app_env(repo) == {}


def test_root_compose_means_no_deploy_lookup(tmp_path):
    repo = _repo(tmp_path, {"compose.yml": BASE})
    (tmp_path / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    assert sidecars.dev_compose(repo) is None


def test_two_base_files_with_databases_are_ambiguous(tmp_path):
    repo = _repo(tmp_path, {"compose.yml": BASE, "docker-compose.yml": BASE})
    assert sidecars.dev_compose(repo) is None


def test_base_file_without_database_means_nothing(tmp_path):
    repo = _repo(tmp_path, {"compose.yml": "services:\n  web:\n    image: caddy:2\n"})
    assert sidecars.dev_compose(repo) is None
    assert sidecars.infra_services(repo) == []


def test_non_empty_secret_template_values_are_still_not_invented(tmp_path):
    """A password the template leaves empty stays empty (trust-auth sidecar); no value is made up."""
    repo = _repo(tmp_path, {"compose.yml": BASE, ".env.example": "POSTGRES_PASSWORD=\nOTHER_TOKEN=\n"})
    variables = sidecars.compose_variables(repo)
    assert variables.get("POSTGRES_PASSWORD") == "" and "OTHER_TOKEN" not in variables
