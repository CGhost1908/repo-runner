"""Fix #538: X_PORT next to a sidecar-translated X_HOST reaches a natively run app (offline, tmp_path)."""
import textwrap

from backend.services import native_sibling_port as nsp
from backend.services import sidecars

PG = [{"name": "db_psql_dev", "port_pairs": [(5432, 5432)]}]


def test_port_follows_translated_host():
    out = nsp.sibling_port_env({"DATABASE_HOST": "127.0.0.1"}, {"DATABASE_PORT": "5432"}, PG)
    assert out == {"DATABASE_PORT": "5432"}


def test_no_signal_changes_nothing():
    assert nsp.sibling_port_env({"DATABASE_HOST": "127.0.0.1"}, {}, PG) == {}
    assert nsp.sibling_port_env({}, {"DATABASE_PORT": "5432"}, PG) == {}
    assert nsp.sibling_port_env({"DATABASE_HOST": "127.0.0.1"}, {"DATABASE_PORT": "5432"}, []) == {}


def test_foreign_or_taken_port_is_left_alone():
    assert nsp.sibling_port_env({"DATABASE_HOST": "127.0.0.1"}, {"DATABASE_PORT": "3306"}, PG) == {}
    assert nsp.sibling_port_env({"DATABASE_HOST": "127.0.0.1"}, {"DATABASE_PORT": "5432"}, PG, ["DATABASE_PORT"]) == {}
    assert nsp.sibling_port_env({"DATABASE_HOST": "127.0.0.1", "DATABASE_PORT": "9"}, {"DATABASE_PORT": "5432"}, PG) == {}
    assert nsp.sibling_port_env({"DATABASE_HOST": "db.example.com"}, {"DATABASE_PORT": "5432"}, PG) == {}


def test_app_listen_port_is_not_a_sibling():
    assert nsp.sibling_port_env({"DATABASE_HOST": "127.0.0.1"}, {"PORT": "5432", "APP_PORT": "5432"}, PG) == {}


def test_compose_environment_and_remap_to_moved_port(tmp_path):
    (tmp_path / "docker-compose.yml").write_text(textwrap.dedent("""\
        services:
          webapp:
            build: .
            environment:
              - "DATABASE_HOST=redirect_db_dev"
              - "DATABASE_PORT=5432"
          redirect_db_dev:
            image: postgres:16
        """), encoding="utf-8")
    sources = sidecars.compose_app_env(tmp_path)
    out = nsp.sibling_port_env({"DATABASE_HOST": "127.0.0.1"}, sources, PG)
    assert out == {"DATABASE_PORT": "5432"}
    assert sidecars.remap_env(out, {5432: 63547}) == {"DATABASE_PORT": "63547"}


def test_compose_host_mapping_gives_the_published_port_fix673(tmp_path):
    """Monamoxie/metton-app (95366e3.log:620): compose `${DB_HOST_PORT:-5434}:5432`, .env DB_PORT=5432 -> app must dial :5434."""
    (tmp_path / "docker-compose.yml").write_text(textwrap.dedent("""\
        services:
          postgres:
            image: postgres:latest
            ports:
              - "${DB_HOST_PORT:-5434}:5432"
        """), encoding="utf-8")
    (tmp_path / ".env").write_text("DB_HOST=postgres\nDB_PORT=5432\nDB_HOST_PORT=5434\n", encoding="utf-8")
    infra = sidecars.infra_services(tmp_path)
    assert [s["port_pairs"] for s in infra] == [[(5434, 5432)]]
    out = nsp.sibling_port_env({"DB_HOST": "127.0.0.1"}, sidecars.read_dotenv(tmp_path / ".env"), infra)
    assert out == {"DB_PORT": "5434"}
    assert sidecars.remap_env(out, {5434: 61000}) == {"DB_PORT": "61000"}  # busy host port still follows the move
    same = [{"name": "db", "port_pairs": [(5432, 5432)]}]  # host == container: behaviour identical to before
    assert nsp.sibling_port_env({"DB_HOST": "127.0.0.1"}, {"DB_PORT": "5432"}, same) == {"DB_PORT": "5432"}

