"""Fix #627: compose'un bagladigi ayar klasoru Dockerfile uygulamasina salt okunur verilir (opendatacube/datacube-ows 4c206d0)."""
import pytest

from backend.services import sidecars

COMPOSE = """services:
  ows:
    build: {context: .}
    environment:
      PYTHONPATH: /src:${PYTHONPATH}
      DATACUBE_OWS_CFG: ${DATACUBE_OWS_CFG}
    volumes:
      - ${OWS_CFG_DIR}:${OWS_CFG_MOUNT_DIR}
      - ./:/src/
      - ./artifacts:/mnt/artifacts
  postgres:
    image: postgres:16
"""
ENV = "DATACUBE_OWS_CFG=config.ows_test_cfg.ows_cfg\nPYTHONPATH=/src\nOWS_CFG_DIR=./integration_tests/cfg\nOWS_CFG_MOUNT_DIR=/src/config\n"
DOCKERFILE = 'FROM ubuntu AS builder\nWORKDIR /build\nCOPY --link . /build/\nFROM ubuntu\nCOPY --from=builder /app /app\nWORKDIR "/home/ubuntu"\n'
CMD = ["docker", "run", "--rm", "--name", "rr_ows_8301", "-p", "8301:8000", "-e", "PORT=8000", "rr_ows"]


def _mounts(root, cmd=CMD, **files):
    base = {"docker-compose.yaml": COMPOSE, ".env": ENV, "Dockerfile": DOCKERFILE, "integration_tests/cfg/ows_test_cfg.py": "ows_cfg = {}\n",
            "artifacts/x": ""}
    for name, text in {**base, **files}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    out = sidecars.join_pod(cmd, root, sidecars.infra_services(root))
    return [b for a, b in zip(out, out[1:]) if a == "-v"], out


def test_config_folder_named_by_the_environment_is_mounted_read_only(tmp_path):
    mounts, cmd = _mounts(tmp_path)
    assert mounts == [f"{(tmp_path / 'integration_tests/cfg').resolve().as_posix()}:/src/config:ro"]
    assert "DATACUBE_OWS_CFG=config.ows_test_cfg.ows_cfg" in cmd and "PYTHONPATH=/src:/src" in cmd and cmd[-1] == "rr_ows"


def test_config_given_as_a_path(tmp_path):
    compose = COMPOSE.replace("${DATACUBE_OWS_CFG}", "/etc2/cfg/ows_test_cfg.py").replace("${OWS_CFG_MOUNT_DIR}", "/etc2/cfg")
    assert _mounts(tmp_path, **{"docker-compose.yaml": compose})[0][0].endswith("/integration_tests/cfg:/etc2/cfg:ro")


@pytest.mark.parametrize("files", [
    {"Dockerfile": "FROM python\nWORKDIR /src\nCOPY . .\n"},
    {"Dockerfile": "FROM python\nCOPY . $HOME/\n"},
    {".env": ENV.replace("ows_test_cfg.", "baska.")},
    {".env": ENV.replace("./integration_tests/cfg", "../disari")},
    {".env": ENV.replace("./integration_tests/cfg", "/var/run/docker.sock")},
    {".env": ENV.replace("./integration_tests/cfg", "./integration_tests/../../disari")},
], ids=["imajda-var", "hedef-bilinmiyor", "dosya-yok", "depo-disi", "docker-sock", "disari-kacis"])
def test_no_mount(tmp_path, files):
    repo = tmp_path / "repo"
    (tmp_path / "disari").mkdir()
    (tmp_path / "disari" / "ows_test_cfg.py").write_text("x", encoding="utf-8")
    assert _mounts(repo, **files)[0] == []


def test_command_with_its_own_mounts_is_untouched(tmp_path):
    assert _mounts(tmp_path, cmd=[*CMD[:-1], "-v", "/x:/app", "rr_ows"])[0] == ["/x:/app"]
