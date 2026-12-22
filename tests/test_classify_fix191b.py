"""Fix #191b: konteyner ici Testcontainers/docker.sock ihtiyaci gercek Docker kesintisi (docker_unavailable) degildir.

Ana makinede Docker calisirken (konteyner basladi, imaj cekildi) konteynerin icindeki build Docker soketi bulamazsa
log_tail bu imzalari tasir. Sinif ``needs_docker_socket`` olur; gercek daemon kesintisi imzalari degismez.
Ornekler docs/trial-runs/results.jsonl'deki gercek log_tail satirlaridir. Ag ve surec kullanilmaz.
"""
import pytest

from tools.trials.classify import classify_log, superclass

IN_CONTAINER = [
    ["\tUnixSocketClientProviderStrategy: failed with exception InvalidConfigurationException (Could not find unix domain socket). Root cause NoSuchFileException (/var/run/docker.sock)",
     "[ERROR] Could not find a valid Docker environment. Please check configuration."],  # rajadilipkolli/spring-boot-microservices-series-v2
    ["[ERROR] Failed to execute goal ...build-image-no-fork failed: Connection to the Docker daemon at '/var/run/docker.sock' failed"],  # terrakube-io/terrakube
]

REAL_OUTAGE = [
    ["error during connect: Get \"http://%2F%2F.%2Fpipe%2FdockerDesktopLinuxEngine/v1.51/containers/json\": open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified."],
    ["Cannot connect to the Docker daemon at npipe:////./pipe/docker_engine. Is the docker daemon running?"],
    ["Docker Desktop çalışmıyor"],
]


@pytest.mark.parametrize("lines", IN_CONTAINER)
def test_in_container_docker_need_is_not_outage(lines):
    assert classify_log(lines, "start") == "needs_docker_socket"


@pytest.mark.parametrize("lines", REAL_OUTAGE)
@pytest.mark.parametrize("stage", ["install", "start"])
def test_real_outage_stays_docker_unavailable(lines, stage):
    assert classify_log(lines, stage) == "docker_unavailable"


def test_superclass():
    assert superclass("docker_unavailable") == "ortam"
    assert superclass("needs_docker_socket") == "arac_siniri"  # Repo Runner soketi baglayarak cozebilir
