"""Fix #815: indirilirken kaybolan katman bir kez yeniden indirilir (cezarykluczynski/stapi)."""
from backend.services import docker_pull_retry as rule

STORE = "/var/lib/desktop-containerd/daemon/io.containerd.content.v1.content"
LOST = (f'docker: failed commit on ref "layer-sha256:{"d6" * 32}": commit failed: rename {STORE}/ingest/07/data '
        f'{STORE}/blobs/sha256/d6: no such file or directory')
SVC = {"run_command": "docker run --rm eclipse-temurin:25-jdk ./gradlew bootRun"}


def test_lost_content_of_the_app_image_is_pulled_again():
    line = f"docker: Error response from daemon: NotFound: content digest sha256:{'e7' * 32}: not found"
    assert rule.plan_retry({}, [line], SVC)


def test_lost_layer_is_pulled_again_once():
    run = {}
    assert rule.plan_retry(run, [LOST, "Run 'docker run --help' for more information"], SVC)
    assert rule.plan_retry(run, [LOST], SVC) is None


def test_disk_problems_are_not_retried():
    for problem in ("no space left on device", "read-only file system", "input/output error"):
        assert rule.plan_retry({}, [LOST.replace("no such file or directory", problem)], SVC) is None
