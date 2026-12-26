"""Fix #846: `Starting server on 0.0.0.0:8000` satiri uygulamanin portunu soyler (qarax/qarax)."""
import pytest

from backend.services import container_web_port_retry as rule

SVC = {"run_command": 'docker run --rm -p 8308:50051 -e PORT=50051 -w /app rust:1 sh -c "cargo run"'}


def test_port_moves_to_the_announced_one():
    line = '{"v":0,"name":"qarax","msg":"Starting server on 0.0.0.0:8000","level":30}'
    svc, port = rule.plan_retry({}, [line], SVC)
    assert port == 8000 and "-p 8308:8000 -e PORT=8000 " in svc["run_command"]


@pytest.mark.parametrize("line", [
    "Starting gRPC server on 0.0.0.0:8000", "Starting server on 127.0.0.1:8000", "Starting metrics server on 0.0.0.0:9090",
    "TCP listener started on port 8000", "Starting server on 0.0.0.0:50051"])
def test_other_lines_do_not(line):
    assert rule.plan_retry({}, [line], SVC) is None
