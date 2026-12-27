"""Fix #291: a compose `pgvector/pgvector` database is a postgres sidecar (it matched no infra keyword before)."""
from backend.services import sidecars


def _infra(tmp_path, body):
    (tmp_path / "docker-compose.yml").write_text(body, encoding="utf-8")
    return sidecars.infra_services(tmp_path)


COMPOSE = (
    "services:\n  web:\n    build: .\n  db:\n    image: pgvector/pgvector:pg16\n    environment:\n"
    "      POSTGRES_PASSWORD: pw\n    ports:\n      - \"5432:5432\"\n  redis:\n    image: redis:7-alpine\n"
)


def test_pgvector_db_is_started_next_to_redis(tmp_path):
    out = _infra(tmp_path, COMPOSE)
    assert [s["name"] for s in out] == ["db", "redis"]
    assert out[0]["image"] == "pgvector/pgvector:pg16" and out[0]["port_pairs"] == [(5432, 5432)]


def test_pgvector_without_ports_gets_postgres_port(tmp_path):
    out = _infra(tmp_path, "services:\n  db:\n    image: ankane/pgvector\n")
    assert out[0]["port_pairs"] == [(5432, 5432)]


def test_pgvector_without_password_gets_local_trust_default(tmp_path):
    out = _infra(tmp_path, "services:\n  db:\n    image: pgvector/pgvector:pg16\n")
    assert out[0]["auth_defaults"] == ["POSTGRES_HOST_AUTH_METHOD=trust"]


def test_pgvector_management_ui_is_still_skipped(tmp_path):
    assert _infra(tmp_path, "services:\n  ui:\n    image: example/pgvector-admin:1\n") == []


def test_plain_postgres_and_redis_unchanged(tmp_path):
    out = _infra(tmp_path, "services:\n  db:\n    image: postgres:16\n  r:\n    image: redis:7\n")
    assert [(s["image"], s["port_pairs"]) for s in out] == [("postgres:16", [(5432, 5432)]), ("redis:7", [(6379, 6379)])]
