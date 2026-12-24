"""Fix #368: compose uygulama servisinin `environment` anahtarlari (yalniz baglanti olanlar degil) yerel surece verilir.

healthysync sinifi: uygulama `os.environ` okur (`API_TOKEN is required.`), degerler `.env.example`'da / `${X:-v}` varsayilaninda.
Ag yok, surec yok; yalniz tmp_path."""
from pathlib import Path

from backend.services import compose_native_env as cne

COMPOSE = """services:
  db:
    image: postgres:16-alpine
    environment:
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?Set it}
  api:
    build: .
    environment:
      DATABASE_URL: postgresql+psycopg://u:${POSTGRES_PASSWORD}@db:5432/app
      API_TOKEN: ${API_TOKEN:?Set API_TOKEN}
      TOKEN_HASH_SECRET: ${TOKEN_HASH_SECRET:?Set it}
      HOSTED_PROVISIONING_ENABLED: ${HOSTED_PROVISIONING_ENABLED:-false}
      MUST_BE_SET: ${NOT_DEFINED_ANYWHERE:?missing}
      EMPTY_DEFAULT: ${EMPTY_DEFAULT:-}
      OPENAI_API_KEY: ${OPENAI_API_KEY:-sk-from-example}
      OWN_KEY: ${OWN_KEY:-compose-value}
      FROM_PREFIX: ${FROM_PREFIX:-compose-value}
"""
ENV_EXAMPLE = "POSTGRES_PASSWORD=pw-from-example\nAPI_TOKEN=tok-example\nTOKEN_HASH_SECRET=hash-example\nOPENAI_API_KEY=sk-x\n"
DB = [{"name": "db"}]


def _repo(tmp_path: Path, own_env: str = "") -> list[Path]:
    (tmp_path / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
    (tmp_path / ".env.example").write_text(ENV_EXAMPLE, encoding="utf-8")
    (tmp_path / ".env").write_text(own_env, encoding="utf-8")
    return [tmp_path / n for n in (".env", ".env.example")]


def test_non_connection_keys_resolved_from_repo_values_and_defaults(tmp_path):
    _repo(tmp_path)
    out = cne.app_environment(tmp_path, DB, [])
    assert out["API_TOKEN"] == "tok-example" and out["TOKEN_HASH_SECRET"] == "hash-example"
    assert out["HOSTED_PROVISIONING_ENABLED"] == "false"  # compose varsayilani


def test_keys_the_apps_own_env_files_define_are_left_to_the_app(tmp_path):
    own = _repo(tmp_path, "API_TOKEN=\n")
    assert "API_TOKEN" not in cne.app_environment(tmp_path, DB, own[:1])


def test_sidecar_host_becomes_loopback(tmp_path):
    _repo(tmp_path)
    out = cne.app_environment(tmp_path, DB, [])
    assert out["DATABASE_URL"] == "postgresql+psycopg://u:pw-from-example@127.0.0.1:5432/app"


def test_unresolvable_empty_and_third_party_keys_are_not_invented(tmp_path):
    _repo(tmp_path)
    out = cne.app_environment(tmp_path, DB, [])
    assert "MUST_BE_SET" not in out and "EMPTY_DEFAULT" not in out
    assert "OPENAI_API_KEY" not in out


def test_existing_explicit_values_are_not_overridden(tmp_path):
    _repo(tmp_path, "OWN_KEY=mine\n")
    out = cne.app_environment(tmp_path, DB, [tmp_path / ".env"], explicit=["FROM_PREFIX"])
    assert "OWN_KEY" not in out and "FROM_PREFIX" not in out
    assert out["API_TOKEN"] == "tok-example"


def test_no_compose_or_no_app_service_gives_nothing(tmp_path):
    assert cne.app_environment(tmp_path, DB, []) == {}
    (tmp_path / "docker-compose.yml").write_text("services:\n  db:\n    image: postgres:16\n", encoding="utf-8")
    assert cne.app_environment(tmp_path, DB, []) == {}

