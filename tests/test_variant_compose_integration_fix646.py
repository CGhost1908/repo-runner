"""Fix #646: `docker-compose.integration.yml` (bir test yigini) uygulamanin yan servisi sayilmaz; dev varyantlari eskisi gibi tanınır."""
from backend.services import sidecars

# durable-workflow/waterline: depo kokunde yalniz bu compose var, uygulama testbench.yaml'da sqlite diyor
INTEGRATION = """# Docker Compose for the Waterline service integration test
services:
  mysql:
    image: mysql:8.0
    environment:
      MYSQL_DATABASE: durable_workflow
      MYSQL_USER: workflow
    ports:
      - "33066:3306"
  redis:
    image: redis:7-alpine
    ports:
      - "63799:6379"
"""
MYSQL_DEV = "services:\n  db:\n    image: mysql:8.0\n    ports:\n      - \"3309:3306\"\n"


def _repo(root, files):
    for rel, text in files.items():
        (root / rel).write_text(text, encoding="utf-8")
    return root


def test_integration_compose_is_not_a_dev_stack(tmp_path):
    _repo(tmp_path, {"docker-compose.integration.yml": INTEGRATION,
                     "testbench.yaml": "env:\n  DB_CONNECTION: 'sqlite'\n"})
    assert sidecars.dev_compose(tmp_path) is None
    assert sidecars.infra_services(tmp_path) == []


def test_other_names_with_integration_inside_a_word_are_not_skipped(tmp_path):
    # tek "integration" kelimesi atlanir; ad baska bir sozcugun parcasi ise (`reintegrationdb`) eskisi gibi okunur
    _repo(tmp_path, {"compose.reintegrationdb.yml": MYSQL_DEV})
    assert [s["image"] for s in sidecars.infra_services(tmp_path)] == ["mysql:8.0"]


def test_dev_variant_compose_still_recognised(tmp_path):
    _repo(tmp_path, {"compose.mysql.yml": MYSQL_DEV})
    assert [s["image"] for s in sidecars.infra_services(tmp_path)] == ["mysql:8.0"]


def test_integration_variant_does_not_hide_the_real_compose(tmp_path):
    _repo(tmp_path, {"docker-compose.yml": MYSQL_DEV, "docker-compose.integration.yml": INTEGRATION})
    assert [s["image"] for s in sidecars.infra_services(tmp_path)] == ["mysql:8.0"]
