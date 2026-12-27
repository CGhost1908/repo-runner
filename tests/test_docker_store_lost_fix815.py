"""Fix #815: Docker deposu inen katmani kaybederse (docker run cikis 127) ayni komut bir kez yeniden denenir; agsiz."""
import asyncio

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services.docker_pull_retry import has_signature

# cezarykluczynski__stapi__22c0bd1.log:31-35 (yollar kisaltildi, katman ozeti gercek)
SHA = "d627c6cd40c82281880435422a2d3dab09b2c8beec4fbda1e5c24122ebf01b77"
LOST = (f'docker: failed commit on ref "layer-sha256:{SHA}": commit failed: rename /var/lib/containerd/ingest/07b3/data '
        f'/var/lib/containerd/blobs/sha256/{SHA}: no such file or directory')
LOG = ["Unable to find image 'eclipse-temurin:25-jdk' locally", "fd084133ce32: Pull complete", LOST,
       "Run 'docker run --help' for more information",
       "[ERROR] Application process exited unexpectedly (Exit code: 127)."]


def test_lost_layer_is_retried_once_with_the_same_command(tmp_path, monkeypatch):
    seen, logged = [], []

    async def fake_exec(run_id, req):
        seen.append(req)

    monkeypatch.setattr(routes, "_execute_pipeline", fake_exec)
    stack = type("S", (), {"framework": "java_gradle_docker", "install_command": None,
                           "run_command": "docker run --rm -p 8301:8301 eclipse-temurin:25-jdk"})()
    routes.active_runs["t815"] = {"status": StatusEnum.RUNNING, "logs": list(LOG), "port": 8301}
    try:
        args = ("t815", RunRequest(repo_url="https://example.invalid/o/r", port=8301), tmp_path, tmp_path, stack, logged.append)
        results = [asyncio.run(routes._retry_after_exit(*args)) for _ in range(2)]
    finally:
        routes.active_runs.pop("t815", None)
    assert results == [True, False] and len(seen) == 1  # kosu basina bir kez
    assert seen[0].services[0].run_command == stack.run_command


@pytest.mark.parametrize("line", [
    'docker: failed commit on ref "layer-sha256:abc": commit failed: rename a b: no such file or directory',  # kisa ozet
    'failed commit on ref "index-sha256:' + SHA + '": commit failed: rename a b: permission denied',  # baska neden
    "docker: Error response from daemon: pull access denied for x/y, repository does not exist",
    'failed to resolve reference "docker.io/x/y:1": docker.io/x/y:1: not found',
    "no such file or directory",
])
def test_unrelated_or_permanent_errors_do_not_match(line):
    assert not has_signature([line])


def test_signature_matches_and_old_line_far_above_does_not():
    assert has_signature(LOG) and not has_signature(LOG + ["ok"] * 60)
