"""Fix #611: degeri bos veritabani parolasi tanimsiz sayilir; resmi imaj bos parolayla acilmaz (agsiz)."""
import pytest

from backend.services import sidecars


@pytest.mark.parametrize("image,empty,expected", [
    ("postgres:17-alpine", "POSTGRES_PASSWORD", "POSTGRES_HOST_AUTH_METHOD=trust"),
    ("mysql:8", "MYSQL_ROOT_PASSWORD", "MYSQL_ALLOW_EMPTY_PASSWORD=yes"),
    ("mariadb:11", "MARIADB_ROOT_PASSWORD", "MARIADB_ALLOW_EMPTY_ROOT_PASSWORD=yes"),
])
def test_template_password_left_empty_opens_the_local_sidecar(tmp_path, image, empty, expected):
    # rim-platform/rim-server: deploy/.env.example `POSTGRES_PASSWORD=`, deploy/compose.yml `${POSTGRES_PASSWORD:?...}`
    deploy = tmp_path / "deploy"
    deploy.mkdir()
    (deploy / ".env.example").write_text(f"{empty}=\n", encoding="utf-8")
    (deploy / "compose.yml").write_text(
        f"services:\n  db:\n    image: {image}\n    environment:\n      {empty}: ${{{empty}:?set it in deploy/.env}}\n"
        "  app:\n    image: ghcr.io/x/app\n", encoding="utf-8")
    svc = sidecars.infra_services(tmp_path)[0]
    assert svc["auth_defaults"] == [expected] and expected in svc["env"]


def test_filled_password_is_untouched():
    assert sidecars._default_auth_env("postgres", ["POSTGRES_PASSWORD=x"]) == []
    assert sidecars._default_auth_env("postgres", ["POSTGRES_PASSWORD=", "POSTGRES_HOST_AUTH_METHOD=md5"]) == []
