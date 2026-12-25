"""Fix #617: alt klasorun .env'inden turetilen yan servis, kokteki compose'un veritabanini gizlemez (agsiz)."""
from backend.services import env_loopback_sidecar, shared_pod, sidecars

# vulnwatch/sentinel docker-compose.yml + backend/.env
COMPOSE = """services:
  postgres:
    image: postgres:19.0
    environment: {POSTGRES_USER: sentinel, POSTGRES_PASSWORD: sentinel, POSTGRES_DB: sentinel}
    ports: ["5432:5432"]
  redis:
    image: redis:8.12.2
    ports: ["6379:6379"]
"""
ENV = "DATABASE_URL=postgresql+asyncpg://sentinel:sentinel@localhost:5432/sentinel\nREDIS_URL=redis://localhost:6379/0\n"


def _repo(root, compose=COMPOSE):
    (root / "backend").mkdir()
    (root / "backend" / ".env").write_text(ENV, encoding="utf-8")
    if compose:
        (root / "docker-compose.yml").write_text(compose, encoding="utf-8")
    return root, root / "backend"


def test_root_compose_database_is_started_for_the_backend_folder(tmp_path):
    root, backend = _repo(tmp_path)
    for found in (sidecars.infra_for(backend, root), shared_pod.SharedPod().plan(root, backend, [])):
        assert [(s["name"], s["image"]) for s in found] == [("postgres", "postgres:19.0"), ("redis", "redis:8.12.2")]


def test_sqlalchemy_driver_suffix_is_a_local_postgres(tmp_path):
    root, backend = _repo(tmp_path, compose="")
    pg = next(s for s in sidecars.infra_for(backend, root) if s["name"] == "postgres")
    assert {"POSTGRES_USER=sentinel", "POSTGRES_DB=sentinel", "POSTGRES_PASSWORD=sentinel"} <= set(pg["env"])
    assert env_loopback_sidecar._pg({"DATABASE_URL": "postgresql+asyncpg://u:p@db.example.com/x"}) is None


def test_services_the_root_does_not_define_are_kept_and_own_compose_wins(tmp_path):
    root, backend = _repo(tmp_path, COMPOSE.split("  redis:")[0])
    assert [s["name"] for s in sidecars.infra_for(backend, root)] == ["postgres", "redis"]
    (backend / "docker-compose.yml").write_text("services:\n  cache:\n    image: redis:7\n", encoding="utf-8")
    assert [s["name"] for s in sidecars.infra_for(backend, root)] == ["cache"]
