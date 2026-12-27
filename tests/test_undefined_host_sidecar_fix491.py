"""Fix #491: compose'ta tanimlanmayan (harici agdaki) veritabani adi icin yan servis."""
import pytest

from backend.services import sidecars

# sbaerlocher/savvy docker-compose.yml kesiti
SAVVY = """services:
  api:
    build: {context: .}
    environment:
      DATABASE_URL: 'postgres://postgres:postgres@postgres:5432/savvy?sslmode=disable'
      SMTP_HOST: mail
  app-e2e:
    profiles: [e2e]
    build: {context: .}
    environment:
      DATABASE_URL: 'postgres://postgres:postgres@postgres:5432/savvy_e2e?sslmode=disable'
networks:
  default: {name: dde, external: true}
"""


def _services(tmp_path, text):
    (tmp_path / "docker-compose.yml").write_text(text, encoding="utf-8")
    return sidecars.infra_services(tmp_path)


def test_savvy_gets_its_postgres_under_the_expected_name(tmp_path):
    (svc,) = _services(tmp_path, SAVVY)
    assert svc["name"] == "postgres" and svc["port_pairs"] == [(5432, 5432)]
    assert set(svc["env"]) == {"POSTGRES_USER=postgres", "POSTGRES_PASSWORD=postgres", "POSTGRES_DB=savvy"}
    cmd = sidecars.join_pod(["docker", "run", "-p", "1:1", "golang:1"], tmp_path, [svc])
    assert "DATABASE_URL=postgres://postgres:postgres@postgres:5432/savvy?sslmode=disable" in cmd
    env = sidecars.compose_app_host_env(tmp_path, [svc], [])
    assert env == {"DATABASE_URL": "postgres://postgres:postgres@127.0.0.1:5432/savvy?sslmode=disable"}


@pytest.mark.parametrize("old,new", [
    ("@postgres:5432", "@db.example.com:5432"), ("@postgres:5432", "@10.0.0.5:5432"), ("@postgres:5432", "@postgres:6000"),
    ("external: true", "external: false")])
def test_real_remote_host_or_no_external_network_is_left_alone(tmp_path, old, new):
    assert _services(tmp_path, SAVVY.replace(old, new)) == []


def test_defined_service_is_not_duplicated(tmp_path):
    text = SAVVY.replace("services:\n", "services:\n  postgres:\n    image: postgres:16\n", 1)
    assert [s["image"] for s in _services(tmp_path, text)] == ["postgres:16"]
