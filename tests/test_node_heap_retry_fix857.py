"""Fix #857: Node kendi yigin sinirinda duserse sinir bir kez artirilir (besidka/besidka d9e830c)."""
import pytest

from backend.services import node_heap_retry as heap

LOG = ["[42016:0000019B8A574000]   276386 ms: Mark-Compact 4078.6 (4099.0) -> 4078.2 (4101.0) MB, pooled: 0 MB",
       "FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory"]
_READ = heap.memory_mb
SVC = {"run_command": "pnpm run dev --port 8301", "install_command": "pnpm install"}


@pytest.fixture(autouse=True)
def _memory(monkeypatch):
    monkeypatch.delenv("NODE_OPTIONS", raising=False)
    monkeypatch.setattr(heap, "memory_mb", lambda: (32000, 16000))


def test_limit_grows_once_and_keeps_existing_options():
    run = {heap.ENV_KEY: {"A": "1", "NODE_OPTIONS": "--require x.cjs"}}
    out = heap.plan_retry(run, LOG, SVC)
    assert out == {**SVC, "install_command": None}
    assert run[heap.ENV_KEY] == {"A": "1", "NODE_OPTIONS": "--require x.cjs --max-old-space-size=6148"}
    assert heap.plan_retry(run, LOG, SVC) is None


@pytest.mark.parametrize("memory", [(16000, 7000), (32000, 15000), (8000, 7900), None])
def test_machine_without_room_is_left_alone(monkeypatch, memory):
    monkeypatch.setattr(heap, "memory_mb", lambda: memory)
    assert heap.plan_retry({}, LOG, SVC) is None


@pytest.mark.parametrize("lines, command", [
    (LOG[:1], "npm start"), (LOG[1:], "npm start"), (LOG, "docker run node:22 npm start"),
    (LOG, "node --max-old-space-size=4096 a.js")])
def test_other_failures_and_declared_limits_are_left_alone(lines, command):
    run = {}
    assert heap.plan_retry(run, lines, {"run_command": command}) is None and run == {}


def test_real_memory_is_readable():
    total, free = _READ()
    assert total > free > 0
