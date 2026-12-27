"""Fix #90: management UIs and metric exporters are excluded from infra_services while real infra is kept.
All tests use tmp_path compose files and verify subprocess.run is never invoked."""
import pytest

from backend.services import sidecars


@pytest.fixture(autouse=True)
def forbid_subprocess(monkeypatch):
    calls = []

    def fail_run(*args, **kwargs):
        calls.append(args)
        raise AssertionError(f"subprocess.run must not be called during compose parsing: {args}")

    monkeypatch.setattr(sidecars.subprocess, "run", fail_run)
    return calls


def _write_compose(tmp_path, body: str) -> None:
    (tmp_path / "docker-compose.yml").write_text(body, encoding="utf-8")


@pytest.mark.parametrize("image", [
    "mongo-express",
    "rediscommander/redis-commander",
    "redislabs/redisinsight",
    "provectuslabs/kafka-ui",
    "prometheuscommunity/postgres-exporter",
    "oliver006/redis_exporter",
    "elasticsearch-exporter",
])
def test_tool_images_excluded_from_infra_services(tmp_path, image, forbid_subprocess):
    _write_compose(tmp_path, f"services:\n  tool:\n    image: {image}\n")
    assert sidecars.infra_services(tmp_path) == []
    assert forbid_subprocess == []


@pytest.mark.parametrize("image", [
    "postgres",
    "postgis/postgis",
    "bitnami/postgresql",
    "mysql/mysql-server",
    "mariadb",
    "redis",
    "valkey/valkey",
    "bitnami/redis",
    "mongo",
    "rabbitmq:3-management",
    "confluentinc/cp-kafka",
    "confluentinc/cp-zookeeper",
    "minio/minio",
    "docker.elastic.co/elasticsearch/elasticsearch",
    "axllent/mailpit",
    "nats",
])
def test_real_infra_images_preserved(tmp_path, image, forbid_subprocess):
    _write_compose(tmp_path, f"services:\n  db:\n    image: {image}\n")
    infra = sidecars.infra_services(tmp_path)
    assert len(infra) == 1
    assert infra[0]["image"] == image
    assert forbid_subprocess == []


def test_mixed_compose_keeps_only_infra_in_order(tmp_path):
    _write_compose(
        tmp_path,
        "services:\n"
        "  postgres:\n    image: postgres:16\n"
        "  mongo-ui:\n    image: mongo-express:latest\n"
        "  redis:\n    image: redis:7\n"
        "  redis-ui:\n    image: rediscommander/redis-commander:latest\n",
    )
    infra = sidecars.infra_services(tmp_path)
    assert [s["name"] for s in infra] == ["postgres", "redis"]


def test_skipped_tool_services_returns_tool_names(tmp_path):
    _write_compose(
        tmp_path,
        "services:\n"
        "  postgres:\n    image: postgres:16\n"
        "  mongo-ui:\n    image: mongo-express:latest\n"
        "  redis:\n    image: redis:7\n"
        "  redis-ui:\n    image: rediscommander/redis-commander:latest\n",
    )
    assert sidecars.skipped_tool_services(tmp_path) == ["mongo-ui", "redis-ui"]


def test_skipped_tool_services_ignores_non_infra_app_services(tmp_path):
    _write_compose(
        tmp_path,
        "services:\n"
        "  web:\n    image: nginx:alpine\n"
        "  api:\n    image: python:3.12\n"
        "  metrics:\n    image: oliver006/redis_exporter:latest\n",
    )
    assert sidecars.skipped_tool_services(tmp_path) == ["metrics"]
    assert sidecars.infra_services(tmp_path) == []


def test_empty_compose_returns_empty_lists(tmp_path):
    _write_compose(tmp_path, "")
    assert sidecars.infra_services(tmp_path) == []
    assert sidecars.skipped_tool_services(tmp_path) == []


def test_malformed_yaml_returns_empty_without_crash(tmp_path):
    _write_compose(tmp_path, "services:\n  db:\n    image: [unclosed\n")
    assert sidecars.infra_services(tmp_path) == []
    assert sidecars.skipped_tool_services(tmp_path) == []


def test_missing_compose_returns_empty(tmp_path):
    assert sidecars.infra_services(tmp_path) == []
    assert sidecars.skipped_tool_services(tmp_path) == []


def test_non_dict_services_returns_empty(tmp_path):
    _write_compose(tmp_path, "services: []\n")
    assert sidecars.infra_services(tmp_path) == []
    assert sidecars.skipped_tool_services(tmp_path) == []


def test_is_infra_image_rejects_substring_and_token_tools():
    assert sidecars._is_infra_image("redisinsight") is False
    assert sidecars._is_infra_image("redis_exporter") is False
    assert sidecars._is_infra_image("pgadmin") is False
    assert sidecars._is_infra_image("mongo-express") is False
    assert sidecars._is_infra_image("postgres") is True
    assert sidecars._is_infra_image("rabbitmq") is True


def test_is_infra_image_requires_infra_keyword():
    assert sidecars._is_infra_image("nginx") is False
    assert sidecars._is_infra_image("alpine") is False
