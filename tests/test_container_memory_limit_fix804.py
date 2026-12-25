"""Fix #804: uygulama konteyneri motorun butun bellegini tuketemez (intelligentwolf/WolfStack)."""
import subprocess

import pytest

from backend.services import container_memory

ENGINE = 5154422784  # olculen motor: 4915 MB
RUN = ["docker", "run", "--rm", "--name", "rr_x_8301", "rust:1", "sh", "-c", "cargo run"]


def test_docker_run_gets_a_limit_below_engine_memory():
    out = container_memory.limited(RUN, ENGINE)
    assert out == ["docker", "run", "--memory", "4147m", "--memory-swap", "4659m", *RUN[2:]]


@pytest.mark.parametrize("cmd, total", [
    (["npm", "start"], ENGINE),
    (["docker", "compose", "up"], ENGINE),
    (["docker", "run", "--memory=2g", "x"], ENGINE),
    (["docker", "run", "-m", "2g", "x"], ENGINE),
    (RUN, None),
    (RUN, 1500 * 1024 * 1024),
])
def test_other_commands_are_unchanged(cmd, total):
    assert container_memory.limited(cmd, total) == cmd


def test_unreachable_engine_means_no_limit(monkeypatch):
    def frozen():
        raise subprocess.TimeoutExpired("docker", 10)

    monkeypatch.setattr(container_memory, "_engine_memory", frozen)
    assert container_memory.engine_memory() is None
