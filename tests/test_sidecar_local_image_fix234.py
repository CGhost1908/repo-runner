"""Fix #234: repo-built local infra images (RAWeb `mariadb-pv:10`) are mapped to the official image."""
from pathlib import Path

from backend.services import sidecars


def _compose(tmp_path: Path, body: str) -> Path:
    (tmp_path / "docker-compose.yml").write_text(body, encoding="utf-8")
    return tmp_path


def test_local_mariadb_image_maps_to_official_with_major_tag(tmp_path):
    repo = _compose(tmp_path, "services:\n  db:\n    build: ./docker/mariadb\n    image: mariadb-pv:10\n")
    assert sidecars.infra_services(repo)[0]["image"] == "mariadb:10"


def test_registry_prefix_and_non_version_tag_fall_back_to_latest(tmp_path):
    repo = _compose(tmp_path, "services:\n  db:\n    build: .\n    image: ghcr.io/acme/postgres-custom:dev\n")
    assert sidecars.infra_services(repo)[0]["image"] == "postgres:latest"


def test_official_images_and_pulled_images_are_unchanged(tmp_path):
    repo = _compose(tmp_path, "services:\n  a:\n    image: mariadb:10.11\n  b:\n    build: .\n    image: redis:7\n"
                              "  c:\n    image: postgres-custom:1\n")
    assert [s["image"] for s in sidecars.infra_services(repo)] == ["mariadb:10.11", "redis:7", "postgres-custom:1"]
