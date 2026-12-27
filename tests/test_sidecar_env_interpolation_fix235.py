"""Fix #235: compose `${VAR}` / `${VAR:-default}` in sidecar environment resolve from repo env files, never the host."""
from pathlib import Path

from backend.services import sidecars


def _repo(tmp_path: Path, compose: str, **files: str) -> Path:
    (tmp_path / "docker-compose.yml").write_text(compose, encoding="utf-8")
    for name, body in files.items():
        (tmp_path / name).write_text(body, encoding="utf-8")
    return tmp_path


COMPOSE = """services:
  db:
    image: postgres:16
    environment:
      POSTGRES_USER: ${POSTGRES_USER}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-fallback}
      POSTGRES_DB: aredl
      EXTRA: ${NOT_DEFINED_ANYWHERE}
"""


def test_values_resolve_from_env_example(tmp_path):
    repo = _repo(tmp_path, COMPOSE, **{".env.example": 'POSTGRES_USER="aredl"\nPOSTGRES_PASSWORD="asdf"\n'})
    env = sidecars.infra_services(repo)[0]["env"]
    assert "POSTGRES_USER=aredl" in env and "POSTGRES_PASSWORD=asdf" in env
    assert not any(e.startswith("EXTRA=") for e in env)  # unresolved stays dropped (old behaviour)


def test_env_file_beats_template_and_default_applies_when_unset(tmp_path):
    repo = _repo(tmp_path, COMPOSE, **{".env.example": "POSTGRES_USER=a\n", ".env": "POSTGRES_USER=b\n"})
    env = sidecars.infra_services(repo)[0]["env"]
    assert "POSTGRES_USER=b" in env and "POSTGRES_PASSWORD=fallback" in env


def test_host_environment_is_never_read(tmp_path, monkeypatch):
    monkeypatch.setenv("POSTGRES_USER", "host-secret")
    repo = _repo(tmp_path, COMPOSE)
    env = sidecars.infra_services(repo)[0]["env"]
    assert not any("host-secret" in e for e in env)


def test_unresolved_only_keeps_previous_trust_default(tmp_path):
    repo = _repo(tmp_path, "services:\n  db:\n    image: postgres:16\n    environment:\n      POSTGRES_PASSWORD: ${PW}\n")
    s = sidecars.infra_services(repo)[0]
    assert s["env"] == ["POSTGRES_HOST_AUTH_METHOD=trust"]
