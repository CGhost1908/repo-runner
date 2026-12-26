"""Fix #853: yalniz kapsayicida anlamli compose degerleri yerel surece verilmez (openwaka/openwaka b3a5fce)."""
import pytest

from backend.services import compose_native_env as cn

COMPOSE = """services:
  web:
    build: .
    environment:
      DOCKER_HOST: unix:///run/box/docker.sock
      SECRETS_DIR: /run/secrets-x
      KEY_FILE: /run/secrets-x/key
      OTHER_DIR: /run/secrets-xy
      UPLOADS: /data/up
      MODE: trial
    volumes:
      - secrets:/run/secrets-x:ro
      - ./data:/data
      - {type: volume, source: v, target: /run/box}
"""


def test_docker_address_and_named_volume_paths_stay_in_the_container(tmp_path):
    (tmp_path / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
    assert cn.app_environment(tmp_path, [], []) == {"OTHER_DIR": "/run/secrets-xy", "UPLOADS": "/data/up", "MODE": "trial"}


@pytest.mark.parametrize("volumes, folders", [
    (["db:/var/lib/x/"], ("/var/lib/x",)), (["./a:/b", "/c:/d", "${H}:/e", "/only"], ()), (None, ())])
def test_only_named_volumes_count(volumes, folders):
    assert cn._volume_folders({"volumes": volumes}) == folders
