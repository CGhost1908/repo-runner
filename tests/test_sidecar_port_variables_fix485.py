"""Fix #485: compose `ports:` icindeki `${VAR-varsayilan}` cozulur (safe-client-gateway redis portu hic bulunmuyordu)."""
import pytest

from backend.services import sidecars

COMPOSE = "services:\n  s:\n    image: {image}\n    ports:\n      - '{port}'\n      - 8001:8001\n"


@pytest.mark.parametrize("image,port,pair", [
    ("redis/redis-stack:7.2.0-v10", "${REDIS_PORT-6379}:${REDIS_PORT-6379}", (6379, 6379)),
    ("postgres:18", "${POSTGRES_TEST_PORT:-5433}:5432", (5433, 5432)),
    ("postgres:18", "${FROM_ENV}:5432", (6000, 5432)),
    ("postgres:18", "${UNKNOWN}:5432", (5432, 5432)),  # cozulemeyen: eski davranis
])
def test_port_variables(tmp_path, image, port, pair):
    (tmp_path / ".env.example").write_text("FROM_ENV=6000\n", encoding="utf-8")
    (tmp_path / "docker-compose.yml").write_text(COMPOSE.format(image=image, port=port), encoding="utf-8")
    assert sidecars.infra_services(tmp_path)[0]["port_pairs"] == [pair, (8001, 8001)]
